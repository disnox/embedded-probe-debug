"""Deterministic recorder tests. No driver imports, even on the CLI error path."""
from contextlib import nullcontext, redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import jlink_record as ls


class Clock:
    now = 0.

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Recorder(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.clock = Clock()
        self.cfg = ls.config(hz=8)

    def run_source(self, read=ls.simulate, seconds=1, **options):
        return ls.acquire(self.root, self.cfg, nullcontext(read), seconds, clock=self.clock, **options)

    def check_interrupted(self, reason, samples):
        status = ls.io.load(self.root / 'status.json')
        self.assertEqual((status['state'], status['total'], status['reason']), ('interrupted', samples, reason))

    def test_delay_skips_ticks(self):
        def slow(t):
            if t == .25:
                self.clock.sleep(.375)
            return ls.simulate(t)
        status = self.run_source(slow)
        self.assertEqual((status['total'], status['gaps'], status['max_gap_s']), (5, 1, .5))
        self.assertEqual(status['rate_hz'],4/.875)
        self.assertEqual(len((self.root/'samples.csv').read_text().splitlines()),6)
        with self.assertRaisesRegex(ValueError,'new session'):
            self.run_source()
        self.assertEqual(ls.io.load(self.root/'status.json'), status)

    def test_single_sample(self):
        status = self.run_source(seconds=.1)
        self.assertEqual((status['state'],status['total']), ('sealed',1))
        self.assertIsNone(status['rate_hz'])
        self.assertIsNone(status['max_gap_s'])

    def test_bad_row_never_written(self):
        with self.assertRaisesRegex(ValueError,'non-finite'):
            self.run_source(lambda t: [1,2,float('nan')] if t else ls.simulate(t))
        self.check_interrupted('ValueError',1)
        self.assertEqual(len((self.root/'samples.csv.part').read_text().splitlines()),2)

    def test_width(self):
        with self.assertRaisesRegex(ValueError,'width'):
            self.run_source(lambda t:[1])
        self.check_interrupted('ValueError',0)

    def test_keyboard_interrupt(self):
        def stop(t):
            if t:
                raise KeyboardInterrupt
            return ls.simulate(t)
        with self.assertRaises(KeyboardInterrupt):
            self.run_source(stop)
        self.check_interrupted('KeyboardInterrupt',1)

    def test_disk_full(self):
        with patch.object(ls.os,'fsync',side_effect=OSError(28,'disk full')), self.assertRaises(OSError):
            self.run_source()
        self.check_interrupted('OSError',8)
        self.assertTrue((self.root/'samples.csv.part').exists())

    def test_last_receipt_failure(self):
        original = ls.status_file
        def fail_seal(root, status):
            if status['state']=='sealed':
                raise OSError('cannot replace receipt')
            original(root,status)
        with patch.object(ls,'status_file',fail_seal), self.assertRaises(OSError):
            self.run_source()
        self.assertTrue((self.root/'samples.csv').exists())
        self.check_interrupted('OSError',8)

    def test_elf_changed_during_read(self):
        elf=self.root/'mock.elf'
        elf.write_bytes(b'fixture')
        def changed(t):
            if t:
                elf.write_bytes(b'new fixture')
            return ls.simulate(t)
        with self.assertRaisesRegex(ValueError,'ELF changed'):
            self.run_source(changed,elf=elf,plan={'elf_sha256':ls.raw_digest(elf)})
        self.check_interrupted('ValueError',1)

    def test_stale_plan_rejected_before_backend(self):
        cfg=self.root/'cfg.json'
        ls.io.save(cfg,{'field_order':['old']})
        args=['jlink_record','jlink','fixture.elf',str(cfg),'--plan',str(cfg),'--attach','--seconds','1',
              '--out',str(self.root/'unused')]
        with patch('sys.argv',args), patch.object(ls.probe,'plan_for',return_value={'field_order':['new']}), \
                patch.object(ls.probe,'reader') as reader, redirect_stderr(StringIO()) as stderr, \
                self.assertRaises(SystemExit):
            ls.main()
        reader.assert_not_called()
        self.assertIn('plan or ELF changed',stderr.getvalue())

    def test_record_files_only(self):
        with patch('socket.socket',side_effect=AssertionError('unexpected network access')):
            self.run_source()
        self.assertEqual({p.name for p in self.root.iterdir()}, {'profile.json','status.json','samples.csv'})

    def test_requires_explicit_attach(self):
        args=['jlink','fixture.elf','profile.json','--plan','reviewed.json','--seconds','1','--out','new']
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            ls.build_parser().parse_args(args+['--att'])
