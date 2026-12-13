import unittest
from scripts import investigate as diag


class Rules(unittest.TestCase):
    def test_threshold_and_missing(self):
        rule = dict(metric=['feedback','rms'],when='above',threshold=1.5)
        pair = dict(metrics={'feedback':{'rms':dict(before=2,after=1)}})
        self.assertTrue(diag.evaluate(rule,pair,'before')['observed'])
        self.assertFalse(diag.evaluate(rule,pair,'after')['observed'])
        self.assertIsNone(diag.evaluate(rule,dict(metrics={}), 'after')['observed'])
        with self.assertRaises(ValueError):diag.evaluate(dict(rule,threshold=True),pair,'after')
