import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from scripts import acquisition as ac, observe_plan, snapshot, diagnose, trace_io as io


class Acquisition(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        self.cfg=dict(capacity=4,channels={'speed':'rpm'},tick_hz=1000,post_frames=1,
                      epoch=4,schema=12,max_gap_s=.002)
        self.header=ac.HEADER.pack(0x32435045,4,12,1,4,1000,1,4,3,1,0,3)
        self.frames=b''.join(struct.pack('<IIf',i&ac.MASK,i&ac.MASK,i) for i in (1,-2,-1,0))

    def test_wrapped_counters_and_slots(self):
        rows,k=ac.decode(self.header+self.frames,self.cfg)
        self.assertEqual(k,2)
        self.assertEqual([row[2] for row in rows],[-2,-1,0,1])
        s=ac.export(rows,k,self.cfg,self.path,'fixture')
        self.assertEqual(s['time_s'],[-.002,.001])
        self.assertEqual((s['loss'],s['missing']),('none',0))

    def test_incomplete_or_disagreeing_ring(self):
        data=self.header+self.frames
        for bad in (data[:12],data[:-4],data[:44]+bytes(4)+data[48:],data+bytes(4)):
            with self.assertRaises(ValueError):ac.decode(bad,self.cfg)
        for key in ('schema','epoch','capacity','tick_hz','post_frames'):
            with self.assertRaises(ValueError):ac.decode(data,{**self.cfg,key:8})

    def test_mid_fetch_change_and_partial_fill(self):
        header=ac.HEADER.pack(0x32435045,4,12,1,4,1000,2,2,0,1,0,3)
        data=header+self.frames
        def read(i,n):
            self.assertLessEqual(i+n,72)
            return data[i:i+n]
        self.assertEqual(snapshot.fetch(SimpleNamespace(block=read),self.cfg,96),data[:72]+bytes(24))
        source=iter([header,data[:72],self.header])
        with self.assertRaisesRegex(ValueError,'changed'):
            snapshot.fetch(SimpleNamespace(block=lambda i,n:next(source)),self.cfg,96)

    def test_rtt_and_uart_loss(self):
        data=b''.join(struct.pack('<IIf',i,i,float(i)) for i in (1,3,6))
        cfg=dict(self.cfg,format='frames',trigger_index=1)
        rows,k=ac.decode(data,cfg)
        s=ac.export(rows,k,cfg,self.path,'fixture')
        self.assertEqual((s['missing'],s['gaps'],s['loss']),(3,1,'detected'))
        for bad in (dict(pre_frames=2),dict(post_frames=2),dict(expected_frames=4)):
            with self.assertRaises(ValueError):ac.export(rows,k,dict(cfg,**bad),self.path,'x')
        with self.assertRaises(ValueError):ac.decode(data[:-1],cfg)

    def test_reset_and_nonfinite(self):
        for b in [(9,11,12),(10,11,0),(11,10,12),(11,9,12),(11,11,float('nan'))]:
            with self.assertRaises(ValueError):ac.export([(10,10,1),b],0,self.cfg,self.path,'x')

    def test_telemetry_stride(self):
        p=self.path/'src.csv'
        p.write_text('seq,cycles,speed\n2,3,0\n4,4,1\n6,5,2\n')
        cfg=dict(self.cfg,format='csv',stride=2,sequence='seq',tick='cycles',trigger_index=1)
        s=ac.ingest(p,cfg,self.path)
        self.assertEqual((s['missing'],s['median_hz']),(0,1000))

    def test_strategy(self):
        cfg=dict(pre_s=.02,post_s=.05,synchronous=True,rise_s=.002,channels=2,
                 sources=[dict(kind='poll',hz=40),dict(kind='ram',hz=5000,bytes=100),
                          dict(kind='serial',hz=5000,payload_Bps=1000,history_s=1,sync_evidence='frame'),
                          dict(kind='scope',hz=5000,history_s=1,sync_evidence='ADC trigger')])
        s=ac.budget(cfg)
        self.assertEqual(s['selected'],3)
        self.assertEqual(s['candidates'][1]['ram_bytes'],48+351*16)
        cfg['sources'][-1].pop('sync_evidence')
        self.assertIsNone(ac.budget(cfg)['selected'])

    def test_lexical_pointer(self):
        (self.path/'speed.c').write_text('void run(void){\n// app->speed=0;\n app->speed = app->cmd;\n}\n')
        refs,_=observe_plan.references(self.path,[],['M1.speed','M1.cmd'],{'app':'M1'})
        site,=refs['M1.speed']
        self.assertEqual((site['line'],site['write'],site['dependencies']),(3,True,['M1.cmd']))

    def test_instance_ranking(self):
        symbols=[dict(name=n,type='f32') for n in ('M2.speed.ref','M1.speed.ref','M1.speed.fbk','M1.iq')]
        r=observe_plan.rank(symbols,'速度跟踪','M1')
        self.assertEqual(r['feedback'][0][1]['name'],'M1.speed.fbk')
        self.assertEqual(len(r['command']),1)
        self.assertEqual(r['actuator'][0][1]['name'],'M1.iq')

    def test_observation_vs_hypothesis(self):
        (self.path/'samples.csv').write_bytes(b'time_s,v\n0,0\n1,0\n')
        sha=ac.wc.raw_digest(self.path/'samples.csv')
        io.save(self.path/'origin.json',{'samples_sha256':sha})
        io.save(self.path/'quality.json',dict(samples_sha256=sha,restrictions=[],timing='row-only',
                                             skew_max_s=None,synchronous_comparison=False))
        io.save(self.path/'metrics.json',dict(samples=2,signals={'v':{}},raw_sha256=sha,events=[],event_counts={'连续等值':1}))
        s=diagnose.diagnose(self.path,{'signals':{'feedback':'v'}})
        self.assertEqual(s['verdict'],'undetermined')
        self.assertEqual(s['hypotheses'][0]['check'],'frozen')
        with self.assertRaises(ValueError):
            diagnose.diagnose(self.path,{'recorded_elf_sha256':'A'},{'elf_sha256':'B'})
