import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import waveform_capture as capture


class CaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raw = Path(tmp.name) / 'data.csv'
        self.raw.write_bytes(b't,frame\n0,1\n1,1\n2,1\n')
        self.cfg = dict(time=dict(column='t', unit='ms', max_gap_s=.001, source='synthetic'),
                        window_s=[0,.002], required_columns=['frame'], mode='continuous',
                        loss='none', loss_evidence='fixture')

    def run_cli(self, *args, expected=0):
        path = self.raw.with_suffix('.json')
        path.write_text(json.dumps(self.cfg), encoding='utf-8')
        proc = subprocess.run([sys.executable,'-B',capture.__file__,self.raw,path,*args],
                              timeout=10, capture_output=True)
        self.assertEqual(proc.returncode, expected, proc.stderr)
        if expected == 0:
            return json.loads(proc.stdout)

    def test_legacy_output_and_interop(self):
        old = self.run_cli()
        new = self.run_cli('--interop')
        self.assertEqual(new.pop('clock'), 'synthetic')
        self.assertEqual(new.pop('raw_sha256'), hashlib.sha256(self.raw.read_bytes()).hexdigest())
        self.assertEqual(new, old)
        self.assertEqual(old['status'], 'covered')
        self.assertEqual(old['actual_window_s'], [0,.002])

    def test_requires_explicit_clock(self):
        self.cfg['time'].pop('source')
        self.run_cli('--interop', expected=2)
        self.assertEqual(self.run_cli()['status'], 'covered')

    def test_unknown_source_loss(self):
        self.cfg.pop('loss_evidence')
        self.assertEqual(self.run_cli()['status'], 'unverified')

    def test_csv_boundary(self):
        for data in (b't,frame\n0,1\n2,2\n', b't,frame\n0,1\n1,\n2,2\n'):
            self.raw.write_bytes(data)
            self.assertEqual(self.run_cli()['status'], 'partial')
        self.raw.write_bytes(b't,frame\n0,1\n0,2\n')
        self.run_cli(expected=2)
