import csv
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from scripts import jlink_record as ls, jlink_reader as driver


class Fake:
    def __init__(self):
        self.serial_number=98765
        self.closed=False
        self.reads=[]
        self.halt=False
        self.connected=True
        self.contents={0x20000000:[0x3f800000,0xffffffff],0x20000010:[8]}

    def open(self,serial_no):
        self.opened=serial_no

    def disable_dialog_boxes(self):
        pass

    def set_tif(self,iface):
        self.iface=iface

    def connect(self,chip_name,speed):
        self.target=chip_name,speed

    def target_connected(self):
        return self.connected

    def halted(self):
        return self.halt

    def memory_read32(self,addr,count):
        self.reads.append((addr,count))
        return self.contents[addr][:count]

    def close(self):
        self.closed=True


class JLinkTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.link=Fake()
        self.backend=SimpleNamespace(JLink=lambda:self.link,enums=SimpleNamespace(JLinkInterfaces=SimpleNamespace(SWD=1)))
        self.plan={'target':'chip','probe_sn':98765,'speed_khz':1000,'units':{},'fields':{
            'counter':{'address':'0x20000010','kind':'u32'},'value':{'address':'0x20000000','kind':'f32'},
            'delta':{'address':'0x20000004','kind':'i32'}}}

    def test_order_and_read_boundary(self):
        with driver.reader(self.plan,self.backend) as read:
            self.assertEqual(read(0),[8,1.,-1])
        self.assertEqual(self.link.target,('chip',1000))
        self.assertEqual(self.link.reads,[(0x20000000,2),(0x20000010,1)])
        self.assertTrue(self.link.closed)

    def test_serial(self):
        self.link.serial_number=1111
        with self.assertRaisesRegex(ValueError,'serial'),driver.reader(self.plan,self.backend):
            self.fail('unexpected connection')
        self.assertTrue(self.link.closed)
        self.assertFalse(hasattr(self.link,'target'))

    def test_halt(self):
        with driver.reader(self.plan,self.backend) as read:
            self.link.halt=True
            with self.assertRaisesRegex(ValueError,'halted'):
                read(0)
        self.assertFalse(self.link.reads)

    def test_short_read(self):
        self.link.contents[0x20000000]=[0]
        with driver.reader(self.plan,self.backend) as read,self.assertRaisesRegex(ValueError,'incomplete'):
            read(0)

    def test_lost_target(self):
        with driver.reader(self.plan,self.backend) as read:
            self.link.connected=False
            with self.assertRaisesRegex(ValueError,'unavailable'):
                read(0)

    def test_capture(self):
        elffile=self.root/'fixture'
        elffile.write_bytes(b'dummy ELF for hash test')
        self.plan['elf_sha256']=ls.raw_digest(elffile)
        status=ls.acquire(self.root,ls.config(self.plan,50),driver.reader(self.plan,self.backend),.28,elffile,self.plan)
        self.assertEqual(status['state'],'sealed')
        self.assertTrue(self.link.closed)
        with (self.root/'samples.csv').open() as stream:
            records=list(csv.reader(stream))
        self.assertEqual(records[0],['time_s','counter','value','delta'])
        self.assertEqual(len(records),status['total']+1)
        self.assertEqual(status['raw_sha256'],ls.raw_digest(self.root/'samples.csv'))

    def test_partial_on_failure(self):
        def broken(t):
            raise OSError('unplugged')
        with self.assertRaises(OSError):
            ls.acquire(self.root,ls.config(),nullcontext(broken),.2)
        self.assertEqual(ls.io.load(self.root/'status.json')['state'],'interrupted')
        self.assertTrue((self.root/'samples.csv.part').exists())
        self.assertFalse((self.root/'samples.csv').exists())

    def test_hc32_lower_sram_and_explicit_swd_dll(self):
        loaded_dlls=[]
        class LibStub:
            def __init__(self,dllpath):
                loaded_dlls.append(dllpath)
        link=Fake()
        link.contents={0x1fff8000:[0x3f800000]}
        backend=SimpleNamespace(
            JLink=lambda lib=None:link,
            library=SimpleNamespace(Library=LibStub),
            enums=SimpleNamespace(JLinkInterfaces=SimpleNamespace(SWD=1)),
        )
        plan={'target':'DM_HC32F448xC_256K','probe_sn':98765,'speed_khz':4000,'sram':['0x1FFF8000','0x20008000'],
              'units':{'vbus':'V'},'fields':{'vbus':{'address':'0x1fff8000','kind':'f32'}}}
        with driver.reader(plan,backend,dll=Path(r'C:\SEGGER\JLink_x64.dll')) as read:
            self.assertEqual(read(0),[1.0])
        self.assertEqual(loaded_dlls,[str(Path(r'C:\SEGGER\JLink_x64.dll'))])
        self.assertEqual(link.reads,[(0x1fff8000,1)])

    def test_subword_u8_i16_u16_coalesced_reads(self):
        # Word at 0x1fff8000 = bytes [0x05 (u8 @ +0), 0xfe (i8 @ +1 = -2), 0x34, 0x12 (u16 @ +2 = 0x1234)]
        link=Fake()
        link.contents={0x1fff8000:[0x1234fe05]}
        backend=SimpleNamespace(JLink=lambda:link,enums=SimpleNamespace(JLinkInterfaces=SimpleNamespace(SWD=1)))
        plan={'target':'DM_HC32F448xC_256K','probe_sn':98765,'speed_khz':4000,'sram':['0x1FFF8000','0x20008000'],
              'units':{},'fields':{
                  'state':{'address':'0x1fff8000','kind':'u8','width_bytes':1},
                  'temp_off':{'address':'0x1fff8001','kind':'i8','width_bytes':1},
                  'adc':{'address':'0x1fff8002','kind':'u16','width_bytes':2},
              }}
        with driver.reader(plan,backend) as read:
            self.assertEqual(read(0),[5,-2,0x1234])
        # All three fields share one 32-bit aligned bus read!
        self.assertEqual(link.reads,[(0x1fff8000,1)])
