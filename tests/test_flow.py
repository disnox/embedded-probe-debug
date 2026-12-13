import tempfile
import unittest
from pathlib import Path
from scripts import flow


class Planning(unittest.TestCase):
    def test_bind_instances_and_arguments(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root/'axis.c').write_text('''void inner(A *x, float cmd) { x->out = cmd - x->fb; }
            void outer(A *a) { inner(a, a->ref); }
            void tick(void) { outer(&M1); outer(&M2); }''')
            result = flow.trace(root,{}, {f'{n}.{v}' for n in ('M1','M2') for v in ('ref','fb','out')})
            self.assertEqual({v['write']:v['reads'] for v in result['writes']},
                             {f'{n}.out':[n+'.fb',n+'.ref'] for n in ['M1','M2']})

    def test_keep_references_and_refuse_cross_axis(self):
        r = dict(roles={k:dict(choice='M1.'+k) for k in 'abcd'},flow=dict(writes=[]),
                 metadata={},missing=[],unresolved=[])
        plan = flow.rounds(r,dict(channel_limit=3),['a','b'])
        self.assertEqual([g['signals'] for g in plan['rounds']],
                         [['M1.a','M1.b','M1.c'],['M1.a','M1.b','M1.d']])
        r['roles']['d']['choice']='M2.d'
        self.assertTrue(flow.rounds(r,{},['a','b'])['blocked'])
