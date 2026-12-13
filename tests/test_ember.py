"""No Node, VS Code or probe required. Check the exact official argument boundary."""

import contextlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import ember


SAMPLE = ('\ufefftime,Motor1.SpeedLoop.Fbk [f32],counter [u32]\r\n'
          '2026-01-01T00:00:01.999Z,1,\r\n'
          '2026-01-01T00:00:02.000000Z,,123\r\n'
          '2026-01-01T00:00:02.000001Z,3,124\r\n').encode('utf-8')


class EmberTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root/'project 测试'
        self.tools = self.root/'mcu-variables'
        self.project.mkdir()
        (self.tools/'scripts').mkdir(parents=True)
        for script in ('sampling.js', 'read.js'):
            (self.tools/'scripts'/script).write_bytes(b'fixture')
        self.out = self.project/'data ref'
        self.history = self.out/'history.csv'
        self.content = SAMPLE
        self.meta = {'type': 'csvExport', 'output': str(self.history), 'panelId': 2,
                     'rowCount': 3, 'historyTruncated': False,
                     'from': '2026-01-01T00:00:01.999Z', 'to': '2026-01-01T00:00:02.000Z',
                     'requestedRange': {'resolvedUtc': {'from': '2026-01-01T00:00:01.500Z',
                                                        'to': '2026-01-01T00:00:02.500Z'}}}
        self.before = {'running': True, 'intentEnabled': True, 'canRead': True, 'starting': False,
                       'mode': 'sampling', 'intervalMs': 15}
        self.after = dict(self.before)
        self.calls = []
        self.fail = None
        mock = patch.object(ember.subprocess, 'run', side_effect=self.bridge)
        mock.start()
        self.addCleanup(mock.stop)

    def bridge(self, args, **kwargs):
        self.assertIs(kwargs['shell'], False)
        self.assertIs(kwargs['stdin'], ember.subprocess.DEVNULL)
        self.assertEqual(args[0], 'node')
        self.assertEqual(args[2:4], ['--workspace', str(self.project)])
        if args[1] == str(self.tools/'scripts/sampling.js'):
            self.assertEqual(args[4:], ['--status'])
            step = 'before' if not self.calls else 'after'
            reply = self.before if step == 'before' else self.after
        else:
            self.assertEqual(args[1], str(self.tools/'scripts/read.js'))
            self.assertEqual(args[4:7], ['--export-csv', '--panel', '2'])
            self.assertEqual(args[7], '--last')
            self.assertEqual(float(args[8]), 1.)
            self.assertEqual(args[9:], ['--output', 'data ref/history.csv'])
            step = 'export'
            reply = self.meta
            if self.fail != step:
                with self.history.open('xb') as dst:
                    dst.write(self.content)
        self.calls.append(step)
        if self.fail == step:
            kwargs['stderr'].write(b'{"ok":false,"error":{"code":"BRIDGE_UNAVAILABLE"}}\n')
            return ember.subprocess.CompletedProcess(args, 1)
        kwargs['stdout'].write((ember.io.encode(reply)+'\n').encode('utf-8'))
        return ember.subprocess.CompletedProcess(args, 0)

    def export(self):
        result = ember.run('export', self.tools, self.project, 'data ref', panel=2, last=1.)
        self.assertEqual(result, ember.io.load(self.out/'receipt.json'))
        self.assertEqual(self.calls, ['before', 'export', 'after'])
        return result

    def test_live_switch_does_not_prove_new_samples(self):
        result = ember.run('status', self.tools, self.project, self.out)
        self.assertEqual(self.calls, ['before'])
        self.assertEqual(result['state'], 'queried')
        self.assertFalse(result['sampling_data_confirmed'])
        self.assertFalse(self.history.exists())

    def test_preserve_export_and_shared_state(self):
        r = self.export()
        self.assertEqual(r['state'], 'exported')
        self.assertTrue(r['same_status_fields'])
        self.assertEqual(r['coverage'], 'unverified')
        self.assertEqual(r['csv']['valid'], {'Motor1.SpeedLoop.Fbk [f32]': 2, 'counter [u32]': 2})
        self.assertEqual(r['csv']['rows'], 3)
        self.assertAlmostEqual(r['csv']['max_gap_s'], .001)
        self.assertAlmostEqual(r['csv']['trailing_gap_s'], .499999)
        self.assertEqual(self.history.read_bytes(), SAMPLE)
        with self.assertRaises(FileExistsError):
            self.export()
        self.assertEqual(len(self.calls), 3)

    def test_inactive_sampling_stays_inactive(self):
        self.before.update(running=False, intentEnabled=False, canRead=False, mode='idle')
        self.after = dict(self.before)
        self.assertEqual(self.export()['state'], 'exported')

    def test_truncated_and_changed_status(self):
        self.meta['historyTruncated'] = True
        self.after['intervalMs'] = 25
        r = self.export()
        self.assertFalse(r['same_status_fields'])
        self.assertTrue(r['historyTruncated'])
        self.assertEqual(r['state'], 'inconclusive')

    def test_no_panel_binding(self):
        self.meta.pop('panelId')
        self.assertEqual(self.export()['state'], 'inconclusive')

    def test_mismatched_panel_is_error(self):
        self.meta['panelId'] = 5
        self.assertIn('panelId mismatch', self.export()['error'])

    def test_wrong_count_fails_and_preserves_evidence(self):
        self.meta['rowCount'] = 42
        r = self.export()
        self.assertEqual(r['state'], 'failed')
        self.assertIn('rowCount mismatch', r['error'])
        self.assertEqual(self.history.read_bytes(), SAMPLE)

    def test_duplicate_time_is_not_a_new_sample(self):
        self.content = SAMPLE.replace(b'02.000001Z', b'02.000Z')
        self.assertEqual(self.export()['state'], 'failed')

    def test_wrong_export_interval(self):
        self.meta['requestedRange']['resolvedUtc']['from'] = '2026-01-01T00:00:01.999Z'
        self.assertIn('time interval', self.export()['error'])

    def test_missing_bridge_stops_at_status_query(self):
        self.fail = 'before'
        with contextlib.redirect_stdout(io.StringIO()):
            code = ember.main(['export', '--workspace', str(self.project), '--tools', str(self.tools),
                               '--out', 'data ref', '--panel', '2', '--last', '1'])
        self.assertEqual(code, 1)
        r = ember.io.load(self.out/'receipt.json')
        self.assertEqual(r['calls'][0]['error_code'], 'BRIDGE_UNAVAILABLE')
        self.assertEqual(self.calls, ['before'])

    def test_failed_export_rechecks_status_without_retry(self):
        self.fail = 'export'
        self.assertEqual(self.export()['state'], 'failed')

    def test_protect_project_and_reject_mutations(self):
        for op, folder, panel, seconds in [('start', self.out, None, None), ('stop', self.out, None, None),
                                           ('export', '../outside', 2, 1), ('export', self.root, 2, 1),
                                           ('export', 'data ref', 1001, 3), ('export', 'data ref', 1, float('nan'))]:
            with self.assertRaises(ValueError):
                ember.run(op, self.tools, self.project, folder, panel=panel, last=seconds)
        self.assertFalse(self.calls)
