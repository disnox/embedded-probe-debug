import importlib.util
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import recorder as rec


def config(mode='software'):
    return dict(inputs={f'x{i}': dict(unit='V', source=f'samples[{i}]') for i in range(8)},
                pre_s=.012, post_s=.350, ram_bytes=80000, control_hz=20000, divide=4,
                tick_hz=1000000, sync_evidence='simulated control cycle', max_gap_s=.00021,
                epoch=17, trigger=dict(mode=mode, signal='x0', level=.5))


class TestRecorder(unittest.TestCase):
    def test_budget_and_expressions(self):
        ring, estimate, _ = rec.design(config())
        self.assertEqual((ring['pre_frames'], ring['post_frames'], estimate['ram_bytes']), (60,1750,72488))
        for change in [dict(phase=0, divide=0),dict(ram_bytes=72487),dict(band_hz=501),
                       dict(inputs={'v':dict(source='v();',unit='V')})]:
            with self.assertRaises(ValueError):
                rec.design(dict(config(), **change))

    @unittest.skipUnless(shutil.which('arm-none-eabi-gcc') and importlib.util.find_spec('elftools'), 'ARM GCC + ELF')
    def test_compiled_ring(self):
        for mode in ['software','rising','falling','change']:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)/'build'
                rec.generate(config(mode), path)
                elf = path/'app.elf'
                (path/'app.c').write_text('''
static volatile float samples[8];
static unsigned clock_ticks;
#define EP_CLOCK() (++clock_ticks)
#include "ep_hook.h"
void run(void) {
    if (!ep_begin()) return;
    for (unsigned i=0; i<8000; ++i) {
        samples[0] = (i<400) == FALL ? 1.0f : 0.0f;
        ep_record(i, 0xfffff000u+i*50u, i==397 || i==3);
    }
}
''', encoding='ascii')
                cmd = ['arm-none-eabi-gcc','-std=c11','-Wall','-Werror','-Os','-mcpu=cortex-m4','-mthumb',
                       '-nostdlib','-DEP_ENABLE=1',f'-DFALL={int(mode=="falling")}','app.c','-lgcc',
                       '-Wl,-e,run,-Ttext=0x8000000,-Tbss=0x20000000','-o','app.elf']
                subprocess.run(cmd, cwd=path, check=True)
                ram = ['0x20000000','0x20020000']
                record = rec.verify(path, elf, ram)
                with self.assertRaises(ValueError):rec.verify(path, elf, [ram[0],'0x20008000'])
                timing = dict(elf_sha256=record['elf_sha256'],epoch=17,calls=7401,worst_ticks=1000,
                              clock_hz=100000000,max_fraction=.1)
                self.assertEqual(rec.verify(path,elf,ram,timing)['timing'],'over_budget')
                if importlib.util.find_spec('unicorn'):
                    self.emulate(path,elf,record)

    def emulate(self, path, elf, record):
        from elftools.elf.elffile import ELFFile
        import unicorn as u
        from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_SP, UC_ARM_REG_PC
        cpu = u.Uc(u.UC_ARCH_ARM, u.UC_MODE_THUMB | u.UC_MODE_MCLASS)
        cpu.mem_map(0x8000000,65536)
        cpu.mem_map(0x20000000,131072)
        with elf.open('rb') as f:
            image = ELFFile(f)
            for section in image.iter_sections():
                if section['sh_flags']&2 and section['sh_type']=='SHT_PROGBITS':
                    cpu.mem_write(section['sh_addr'], section.data())
            cpu.reg_write(UC_ARM_REG_SP,0x2001fff0)
            cpu.reg_write(UC_ARM_REG_LR,0x800f001)
            cpu.emu_start(image['e_entry']|1,0x800f000,count=4000000)
        self.assertEqual(cpu.reg_read(UC_ARM_REG_PC),0x800f000)
        data = bytes(cpu.mem_read(int(record['address'],0), record['ring_bytes']))
        cfg = rec.io.load(path/'ring.json')
        rows, index = rec.ac.decode(data,cfg)
        self.assertEqual((len(rows),index,rows[index][0],rows[-1][0]),(1811,60,400,7400))
        self.assertEqual(rec.ac.export(rows,index,cfg,path,'fixture')['missing'],0)
