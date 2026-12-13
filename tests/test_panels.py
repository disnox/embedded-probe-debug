import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from scripts import panels as p


class Panels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.elf = self.root/'app.elf'
        self.elf.write_bytes(b'fixture')
        self.spec = dict(elf='app.elf',elf_sha256=p.ember.raw_digest(self.elf),panel=2,
                         board_evidence='simulation',signals={'x':{'unit':'A','type':'f32'}})
        self.watches = ['old']
        self.running = False
        self.mutations = []

    def call(self,method,**params):
        if method=='variables.list':return dict(elf=str(self.elf))
        if method=='chart.panels.list':return dict(panels=[dict(panelId=2,ready=True)])
        if method=='sampling.status':return dict(running=self.running,starting=False,canRead=self.running)
        if method=='sampling.start':
            self.mutations.append(method)
            self.running = True
            return {}
        self.assertEqual(params['panelId'],2)
        if method=='watch.list':return dict(chart=dict(panelId=2,variables=[dict(name=k,type='f32') for k in self.watches]))
        if method=='chart.history.status':return dict(panelId=2)
        self.assertEqual(method,'watch.add')
        self.mutations.append(method)
        self.watches.extend(params['variables'])
        return {}

    def test_explicit_and_idempotent(self):
        self.assertEqual(p.synchronize(self.call,self.root,self.spec,{})['missing'],['x'])
        self.assertFalse(self.mutations)
        for _ in range(2):p.synchronize(self.call,self.root,self.spec,{},True,True)
        self.assertEqual(self.watches,['old','x'])
        self.assertEqual(self.mutations,['watch.add','sampling.start'])

    def test_wrong_image_and_wrong_panel(self):
        for change in [dict(panel=1),dict(elf_sha256='unknown'),dict(board_evidence='')]:
            with self.assertRaises(ValueError):p.synchronize(self.call,self.root,dict(self.spec,**change),{},True,True)
        self.assertFalse(self.mutations)

    def test_each_signal_must_advance(self):
        path = self.root/'history.csv'
        path.write_text('time,x [f32]\n1970-01-01T00:00:01Z,1\n1970-01-01T00:00:02Z,2\n')
        export = dict(state='exported',same_status_fields=True,csv=p.ember._csv(path),directory=self.root)
        self.assertEqual(p.check_data(self.spec,export,0)['input']['format'],'emberprobe')
        with self.assertRaises(ValueError):p.check_data(self.spec,export,1500)

    @unittest.skipUnless(shutil.which('node'), 'Node.js')
    def test_node_cli_and_history(self):
        tools = self.root/'mcu-variables'
        client = self.root/'_emberprobe'
        client.mkdir()
        (tools/'scripts').mkdir(parents=True)
        self.spec['signals']['x'].update(scale=0.1,offset=-1)
        p.io.save(self.root/'spec.json',self.spec)
        (client/'agent-client.js').write_text('''
exports.call=async(root,op,args)=>{
 const fs=require('fs'), file=root+'/added';
 if(op==='variables.list')return {elf:root+'/app.elf'};
 if(op==='chart.panels.list')return {panels:[{panelId:2,ready:true}]};
 if(op==='sampling.status')return {running:true,starting:false,canRead:true,mode:'live'};
 if(args.panelId!==2)throw Error('panel');
 if(op==='watch.list')return {chart:{panelId:2,variables:fs.existsSync(file)?[{name:'x',type:'f32'}]:[]}};
 if(op==='watch.add'){fs.writeFileSync(file,'x');return {ok:true}};
 if(op==='chart.history.status')return {panelId:2};
 throw Error('unexpected call');
};''')
        (tools/'scripts/sampling.js').write_text('console.log(JSON.stringify({running:true,canRead:true,starting:false,mode:"live"}))')
        (tools/'scripts/read.js').write_text(r'''
const arg=k=>process.argv[process.argv.indexOf(k)+1];
const output=require('path').resolve(arg('--workspace'),arg('--output'));
const now=Date.now(), iso=t=>new Date(t).toISOString();
require('fs').writeFileSync(output,`time,x [f32]\n${iso(now-500)},20\n${iso(now)},30\n`);
console.log(JSON.stringify({output,type:'csvExport',panelId:2,rowCount:2,historyTruncated:false,
requestedRange:{resolvedUtc:{from:iso(now-1000),to:iso(now)}}}));''')
        subprocess.run([sys.executable,'-B',p.__file__,self.root/'spec.json','--workspace',self.root,
                        '--tools',tools,'--add','--collect','1','--out','review'],check=True)
        out = self.root/'review'
        self.assertTrue(p.io.load(out/'receipt.json')['sampling_data_confirmed'])
        self.assertIn(',1.0\n',(out/'scaled.csv').read_text())
