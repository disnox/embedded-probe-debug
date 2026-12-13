"""Exercise HPM plans, SBA lifecycle and Style B offline without a probe."""

import csv
import importlib.util
import struct
import sys
import unittest
import weakref
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from scripts import hpm_sba as h, jlink_reader as probe, jlink_record, plot_session, trace_io as io


class Link:
    serial_number = 123
    hardware_status = SimpleNamespace(VTarget=3300)
    closed = False

    def disable_dialog_boxes(self): pass
    def open(self, serial_no): self.serial = serial_no
    def set_tif(self, mode): return mode == 'JTAG'
    def set_speed(self, khz): self.khz = khz
    def jtag_send(self, *args): pass
    def jtag_flush(self): pass
    def close(self): self.closed = True


class FakeBus(h.Bus):
    def __init__(self, link, allowed, dm):
        super().__init__(link, allowed)
        self.reg = {h.DMCONTROL:dm, h.DMSTATUS:0x400ca2, h.SBCS:h.IDLE, h.SBADDRESS0:0x88}
        self.reads = []
        self.data = {i*4: i for i in range(32)}
        self.data.update({h.DLM_START:0x3f800000, h.DLM_START+4:0xffffffff})

    def dmi(self, reg, value=None):
        if value is None:
            return self.reg[reg]
        if reg == h.SBCS:
            self.reg[reg] = h.IDLE | (value & h.READ_ON_ADDRESS)
        elif reg == h.SBADDRESS0:
            self.reg[reg] = value
            if self.reg[h.SBCS] & h.READ_ON_ADDRESS:
                self.reads.append(value)
                self.reg[h.SBDATA0] = self.data[value]
        elif reg == h.DMCONTROL and value in (0,1):
            self.reg[reg] = value
        else:
            raise AssertionError('unexpected DMI write')


class HpmTests(unittest.TestCase):
    def setUp(self):
        self.link = Link()
        self.backend = SimpleNamespace(JLink=lambda:self.link,
            enums=SimpleNamespace(JLinkInterfaces=SimpleNamespace(JTAG='JTAG')))
        self.bus = FakeBus(self.link, set(), 0)
        self.audit = {}
        self.plan = dict(driver=h.DRIVER,transport=h.TRANSPORT,probe_sn=123,speed_khz=4000,
            initial_dmcontrol=0,target='HPM6E8Y',sram=['0x200000','0x240000'],
            identity={'idcode':hex(h.IDCODE),'dtmcs':hex(h.DTMCS),
                      'ilm_words':[hex(4*i) for i in range(32)],
                      'sample_sha256':sha256(struct.pack('<32I', *range(32))).hexdigest()},
            fields={'v':dict(address='0x200000',width_bytes=4,kind='f32'),
                    'i':dict(address='0x200004',width_bytes=4,kind='i32')})

        def make_bus(link, allowed):
            self.bus.allowed = allowed
            return self.bus

        self.enter_patch(patch.object(h, 'Bus', side_effect=make_bus))
        self.enter_patch(patch.object(h, 'scan', side_effect=lambda link, cmd, width: {1:h.IDCODE,16:h.DTMCS}[cmd]))

    def enter_patch(self, fixture):
        fixture.start()
        self.addCleanup(fixture.stop)

    def session(self):
        return probe.reader(self.plan,self.backend,receipt=self.audit)

    def assert_restored(self, dm):
        self.assertTrue(self.link.closed)
        self.assertEqual(self.bus.reg[h.SBCS],h.IDLE)
        self.assertEqual(self.bus.reg[h.DMCONTROL],dm)
        self.assertEqual(self.bus.reg[h.SBADDRESS0],0x88)

    def test_reads_restore_and_callback_lifetime(self):
        with self.session() as read:
            self.assertEqual(read(0),[1.,-1])
            self.assertEqual(len(read.midpoints),2)
            ref=weakref.ref(read)
        del read
        if sys.implementation.name == 'cpython':
            self.assertIsNone(ref(), 'cyclic callback can outlive the native library')
        self.assertEqual(self.audit['ilm_before'],self.audit['ilm_after'])
        self.assertEqual(self.bus.reads,list(range(0,128,4))+[0x200000,0x200004]+list(range(0,128,4)))
        self.assert_restored(0)

    def test_block_snapshot_is_bounded_and_restores_bus(self):
        self.plan['snapshot']={'bytes':8}
        del self.plan['fields']['i']
        with self.session() as read:
            self.assertEqual(read.block(0,8),struct.pack('<II',0x3f800000,0xffffffff))
            for args in ((0,12),(-4,4),(1,4),(0,2)):
                with self.assertRaises(ValueError):read.block(*args)
        self.assertEqual(self.bus.reads[32:-32],[h.DLM_START,h.DLM_START+4])
        self.assert_restored(0)

    def test_bad_fingerprint_never_reads_dlm(self):
        self.bus.data[4]=0
        with self.assertRaisesRegex(ValueError,'fingerprint'),self.session():
            self.fail('unexpected attach')
        self.assertLess(max(self.bus.reads),h.DLM_START)
        self.assert_restored(0)

    def test_changed_firmware_blocks_seal(self):
        with self.assertRaisesRegex(ValueError,'fingerprint'),self.session() as read:
            read(0)
            self.bus.data[4]=0
        self.assert_restored(0)

    def test_existing_dm_preserved_on_interrupt(self):
        self.plan['initial_dmcontrol']=self.bus.reg[h.DMCONTROL]=1
        with self.assertRaises(KeyboardInterrupt),self.session():
            raise KeyboardInterrupt
        self.assert_restored(1)

    def test_unexpected_dm_never_taken_over(self):
        self.bus.reg[h.DMCONTROL]=1
        with self.assertRaisesRegex(ValueError,'ownership'),self.session():
            self.fail('unexpected attach')
        self.assertEqual(self.bus.reads,[])
        self.assert_restored(1)

    def test_sba_fault_invalidates_session(self):
        with self.assertRaisesRegex(ValueError,'SBA fault'),self.session() as read:
            self.bus.reg[h.SBCS] |= 0x2000
            read(0)
        self.assert_restored(0)

    def test_out_of_range(self):
        for addr in ['0x1ffffc','0x200002','0x240000','0x80000000']:
            self.plan['fields']['v']['address']=addr
            with self.assertRaisesRegex(ValueError,'DLM word'),self.session():
                self.fail('unexpected attach')
        self.assertFalse(hasattr(self.link,'serial'))

    def test_unverified_chip_rejected(self):
        self.plan['target']='HPM-other'
        with self.assertRaisesRegex(ValueError,'unsupported HPM'),self.session():
            self.fail('unexpected attach')

    def test_swd_profile_not_silently_reused(self):
        with self.assertRaises(ValueError):
            probe.watch.sram_window(self.plan['sram'])

    @unittest.skipUnless(importlib.util.find_spec('matplotlib'), 'Matplotlib required')
    def test_sealed_style_b_midpoints_and_tampering(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            elf=root/'example.elf'
            elf.write_bytes(b'test')
            self.plan.update(units={'v':'V'},elf_sha256=jlink_record.raw_digest(elf))
            cfg=jlink_record.config(self.plan,30)
            jlink_record.acquire(root,cfg,self.session(),.21,elf,self.plan,receipt=self.audit)
            plot_session.plot(root,root/'figure')
            bundle=io.load(root/'figure/bundle.json')
            self.assertEqual(bundle['style'],'B')
            for ext in ['png','svg','csv']:
                self.assertEqual(bundle['sha256'][ext],jlink_record.raw_digest(root/f'figure/overview.{ext}'))
            with (root/'figure/overview.csv').open(encoding='utf-8-sig') as f:
                points=list(csv.DictReader(f))
            with (root/'midpoints.csv').open() as f:
                mids=list(csv.DictReader(f))
            self.assertEqual(len(points),len(mids)*2)
            for pair, left, right in zip(mids,points[::2],points[1::2],strict=True):
                self.assertEqual([left['i'],right['v']],['',''])
                self.assertEqual(left['time_s'],format(float(pair['v']),'.8g'))
                self.assertEqual(right['time_s'],format(float(pair['i']),'.8g'))
            (root/'midpoints.csv').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'digest'):
                plot_session.plot(root,root/'tampered')
