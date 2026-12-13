"""Offline project discovery, source evidence and reviewed ARM struct fields."""
import hashlib
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import elf_symbols, jlink_reader, project_inspect as project, watch


class ConfigTests(unittest.TestCase):
    def test_rv32_cmake_and_phase_terms(self):
        data = project.config('CMake','project(motor_rv LANGUAGES C)\nset(FLAGS -march=rv32imac_zicsr -mabi=ilp32)')
        self.assertEqual((data['project'],data['isa'],data['abi']),(['motor_rv'],['rv32imac_zicsr'],['ilp32']))
        cached = project.config('CMake cache','CMAKE_C_COMPILER:FILEPATH=C:/tool/bin/riscv32-unknown-elf-gcc.exe\nOTHER:STRING=value')
        self.assertEqual(cached,{'format':'CMake cache','CMAKE_C_COMPILER':'riscv32-unknown-elf-gcc.exe'})
        board = project.config('CMake board','set(CPU_BOARD_PART HPM6E8YIGN1)\nset(RAM_ORIGIN 0x00200000)\nset(ARCH ${var})')
        self.assertEqual(board['literals'],{'CPU_BOARD_PART':['HPM6E8YIGN1'],'RAM_ORIGIN':['0x00200000']})
        fields = [dict(name='ctrl.sample.'+s) for s in ('ia','ib','ic','vbus')]
        hits = project.search(None,[],fields,['A相电流','B相电流','C相电流','母线电压'],[])
        self.assertEqual([h['count'] for h in hits],[1,1,1,1])
        self.assertEqual([h['candidates'][0]['name'] for h in hits],[f['name'] for f in fields])
        ranked = project.search(None,[],[dict(name='ctrl.ia_gain'),*fields],['A相电流'],[])
        self.assertEqual(ranked[0]['candidates'][0]['name'],'ctrl.sample.ia')
        iq = [dict(name=s) for s in ('ctrl.command.iq','ctrl.iq_limit','ctrl.output.iq')]
        self.assertEqual(project.search(None,[],iq,['交轴电流'],[])[0]['candidates'][0]['name'],'ctrl.output.iq')

    def test_targets_remain_separate(self):
        xml = '<Project xmlns="urn:mdk"><Targets>' + ''.join(
            f'<Target><TargetName>{t}</TargetName><TargetOption><Device>{d}</Device>'
            f'<OutputName>{t}.axf</OutputName></TargetOption></Target>'
            for t,d in [('Boot','ChipA'),('App','ChipB')]) + '</Targets></Project>'
        self.assertEqual(project.config('Keil',xml)['targets'][1],
                         {'TargetName':'App','Device':'ChipB','OutputName':'App.axf'})
        iar = '<project><configuration><name>Debug</name><settings><option><name>OGChipSelectEditMenu</name>' \
              '<state>HC32F4A0</state></option></settings></configuration></project>'
        self.assertEqual(project.config('IAR',iar)['targets'][0]['OGChipSelectEditMenu'],'HC32F4A0')

    def test_detect_ide_make_and_compiler_without_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = {'.cproject':'<cproject><configuration name="Release" artifactExtension="elf">'
                     '<option superClass="com.st.stm32cube.ide.mcu.option.mcu" value="STM32G431CB"/>'
                     '</configuration></cproject>', 'app.ioc':'Mcu.Name=STM32G431CB\nboard=Board1',
                     'CMakeLists.txt':'add_executable(motor.elf main.c)\nexecute_process(COMMAND bad)',
                     'Makefile':'TARGET = app\nLDSCRIPT = linker.ld\nCC = arm-none-eabi-gcc',
                     'compile_commands.json':'[{"command":"arm-none-eabi-gcc -mcpu=cortex-m4 -DSTM32G431xx"}]',
                     'linker.ld':'', 'bad.ewp':'<!DOCTYPE project><project/>', 'bad.uvprojx':'<unfinished>'}
            for name,value in files.items():
                (root/name).write_text(value,encoding='utf-8')
            with patch('subprocess.Popen',side_effect=AssertionError), patch('socket.socket',side_effect=AssertionError):
                info = project.inspect(root)
            formats = {c['format']:c for c in info['configurations']}
            self.assertEqual(formats['STM32CubeIDE']['targets'][0]['mcu'],'STM32G431CB')
            self.assertEqual(formats['STM32CubeMX']['target']['board'],'Board1')
            self.assertEqual(formats['CMake']['target'],['motor.elf'])
            self.assertEqual(formats['Make']['linker'],['linker.ld'])
            self.assertEqual(formats['compilation database']['cpu'],['cortex-m4'])
            self.assertEqual(info['linker_files'],['linker.ld'])
            self.assertEqual(len(info['warnings']),2)
            self.assertEqual(info['board_firmware'],'unknown')
            with self.assertRaises(ValueError):
                project.inspect(root,queries=['speed'])


FIRMWARE = '''typedef struct { float Ref; unsigned reserve; float Fbk; } Loop;
typedef struct { unsigned State; Loop SpeedLoop; float Iq; int offset;
                 unsigned *ptr; float data[1]; unsigned bit:1; } Motor;
extern volatile Motor Motor1;
volatile Motor Motor1;
volatile Motor Motor2;
volatile unsigned mystery;
volatile float current;
volatile union { unsigned word; float real; } overlap;
struct __attribute__((packed)) Packed { char byte; float unaligned; } packed;
void entry(void){
    Motor1.SpeedLoop.Ref = 100; // 转速给定 rpm
    Motor1.SpeedLoop.Fbk = 90; // 实际转速 rpm
    Motor1.Iq = 3; // 交轴电流 A
    mystery = 0; // 散热片温度，0.1 °C/LSB
    /* Motor2.SpeedLoop.Ref = 999; */
}'''


@unittest.skipUnless(shutil.which('arm-none-eabi-gcc') and importlib.util.find_spec('elftools'), 'ARM GCC and pyelftools')
class FieldsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        (cls.root/'main.c').write_text(FIRMWARE,encoding='utf-8')
        cls.elf = cls.root/'motor.elf'
        for filename,debug in [('motor.elf','-gdwarf-4'),('plain.elf','-g0')]:
            subprocess.run(['arm-none-eabi-gcc',debug,'-mcpu=cortex-m4','-mthumb','-nostdlib',
                            '-fno-toplevel-reorder','main.c','-Wl,-e,entry,-Ttext=0x08000000,-Tdata=0x20000000',
                            '-o',filename],check=True,timeout=25,cwd=cls.root)
        cls.cfg = dict(board='sim',target='Sample',probe_sn=42,speed_khz=100,session='offline',
                       sram=['0x20000000','0x20000200'],symbols={'Motor1.SpeedLoop.Fbk':'f32',
                       'Motor1.SpeedLoop.Ref':'f32','Motor1.Iq':'f32'})

    def test_exact_offsets_no_gap_reads(self):
        plan = jlink_reader.plan_for(self.elf,self.cfg)
        self.assertEqual([f['address'] for f in plan['fields'].values()],
                         ['0x2000000c','0x20000004','0x20000010'])
        self.assertEqual(jlink_reader.blocks(plan),[(0x20000004,[(1,'f')]),(0x2000000c,[(0,'f'),(2,'f')])])
        symbols = {s['name']:s for s in elf_symbols.lookup(self.elf)['symbols']}
        self.assertEqual(symbols['Motor1.offset']['type'],'i32')
        self.assertFalse({'Motor1.ptr','Motor1.bit','Motor1.data','overlap','packed.unaligned'} & set(symbols))

    def test_subtree_and_declaration_definition(self):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            src = Path(folder)/'other.c'
            src.write_text('Motor2.SpeedLoop.Ref = 1200;\n',encoding='utf-8')
            info = project.inspect(self.root,self.elf,['转速给定'],source_dirs=[Path(folder).name])
            one,two = info['matches'][0]['candidates']
            self.assertEqual(one['name'],'Motor2.SpeedLoop.Ref')
            self.assertEqual(two['name'],'Motor1.SpeedLoop.Ref')
            self.assertEqual(two['type'],'f32')
            self.assertFalse(two['locations'])
            with self.assertRaises(ValueError):
                project.inspect(self.root,self.elf,source_dirs=['..'])

    def test_reject_wrong_types_and_missing_metadata(self):
        for symbol in ['Motor1','Motor1.ptr','Motor1.bit','Motor1.data','Motor1.ghost','Motor1.SpeedLoop.Ref',
                       'overlap','packed.unaligned','current']:
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                watch.resolve(self.elf,dict(self.cfg,symbols={symbol:'u32'}))
        with self.assertRaises(ValueError):
            watch.resolve(self.root/'plain.elf',self.cfg)
        with self.assertRaises(ValueError):
            watch.resolve(self.elf,dict(self.cfg,sram=['0x20000000','0x20000014']))

    def test_architecture_filter_keeps_riscv_offline(self):
        # Substitute e_machine on a linked fixture solely to test ELF routing without another toolchain.
        with tempfile.TemporaryDirectory() as folder:
            rv = Path(folder)/'demo.elf'
            raw = bytearray(self.elf.read_bytes())
            raw[18:20] = (243).to_bytes(2,'little')
            rv.write_bytes(raw)
            self.assertEqual(elf_symbols.scan(rv.parent)[0]['machine'],'EM_RISCV')
            info = elf_symbols.lookup(rv)
            self.assertIsNone(info['sram'])
            self.assertIn('Motor1.Iq',[s['name'] for s in info['symbols']])
            self.assertEqual(elf_symbols.lookup(rv,bounds=['0x200000','0x240000'])['symbols'],[])
            for bad in [['0','0'],['0','0x100000001'],['-1','0']]:
                with self.assertRaises(ValueError):
                    elf_symbols.lookup(rv,bounds=bad)
            with self.assertRaisesRegex(ValueError,'ARM'):
                jlink_reader.plan_for(rv,self.cfg)

    def test_semantics_ambiguity_and_source(self):
        digest = hashlib.sha256(self.elf.read_bytes()).hexdigest()
        info = project.inspect(self.root,self.elf,['转速给定','实际转速','交轴电流','散热片温度','不存在的量'],expected=digest)
        ref, fb, iq, heat, missing = info['matches']
        self.assertEqual(len(info['images']),2)
        self.assertTrue(info['compared_to_build'])
        self.assertTrue(info['dwarf'])
        self.assertIn('.bss',[s['section'] for s in info['writable_sections']])
        self.assertEqual(info['board_firmware'],'unknown')
        self.assertEqual(ref['count'],2)
        self.assertEqual(ref['candidates'][0]['name'],'Motor1.SpeedLoop.Ref')
        self.assertFalse(ref['candidates'][1]['locations'])
        self.assertEqual(fb['candidates'][0]['name'],'Motor1.SpeedLoop.Fbk')
        self.assertEqual(iq['candidates'][0]['name'],'Motor1.Iq')
        self.assertEqual(iq['candidates'][0]['evidence'],['source','iq'])
        self.assertEqual(heat['candidates'][0]['name'],'mystery')
        self.assertTrue(heat['candidates'][0]['locations'][0]['assignment'])
        self.assertEqual(missing['count'],0)
        with self.assertRaisesRegex(ValueError,'digest'):
            project.inspect(self.root,self.elf,expected='b'*64)
