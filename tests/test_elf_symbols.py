"""Offline project discovery and DWARF symbol lookup."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts import elf_symbols as project


@unittest.skipUnless(shutil.which('arm-none-eabi-gcc') and importlib.util.find_spec('elftools'), 'ARM GCC and pyelftools')
class ProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.elf = cls.root/'loop.elf'
        cls.plain = cls.root/'stripped.axf'
        src = cls.root/'main.c'
        src.write_text('''typedef unsigned tick_t;
            volatile float current;
            volatile int delta;
            volatile tick_t ticks;
            volatile unsigned array[1];
            unsigned *pointer;
            volatile unsigned short small;
            volatile unsigned shared;
            extern volatile unsigned mirror __attribute__((alias("shared")));
            void entry(void){}''', encoding='ascii')
        for path,debug in [(cls.elf,'-gdwarf-4'),(cls.plain,'-g0')]:
            subprocess.run(['arm-none-eabi-gcc','-mcpu=cortex-m4','-mthumb','-nostdlib',debug,
                            '-fno-toplevel-reorder',src,'-Wl,-e,entry,-Ttext=0x08000000,-Tdata=0x20000000',
                            '-o',path],check=True,timeout=20,cwd=cls.root)
        (cls.root/'bad.out').write_bytes(b'not an ELF')

    def test_types(self):
        self.assertEqual({v['path'] for v in project.scan(self.root)},{'loop.elf','stripped.axf'})
        entries = project.catalog(self.elf)['vars']
        self.assertEqual({v['name']:v['type'] for v in entries},
                         {'current':'f32','delta':'i32','ticks':'u32','array[0]':'u32','small':'u16'})
        self.assertTrue(all(v['origin']=='main.c' for v in entries))
        self.assertTrue(all(not v['type'] for v in project.catalog(self.plain)['vars']))

    def test_lookup(self):
        result = project.lookup(self.elf,'CURR')
        self.assertEqual(result['symbols'],[dict(name='current',address='0x20000000',type='f32',source='main.c')])
        self.assertEqual(len(result['elf_sha256']),64)
        self.assertEqual(len(project.lookup(self.elf,'main.c',['0x20000000','0x20000008'])['symbols']),2)
        self.assertFalse(list(self.root.glob('*.html')))

    def test_unsupported_type_is_not_guessed(self):
        self.assertIsNone(project.lookup(self.plain,'current')['symbols'][0]['type'])
        self.assertEqual(project.lookup(self.elf,'pointer')['symbols'],[])
