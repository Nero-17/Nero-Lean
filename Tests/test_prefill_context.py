import unittest,time,tempfile,socket
from pathlib import Path
from unittest.mock import patch
import writer_api,prefill_context as p,packed_context

class Projection(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.o=o=Path(tmp.name)/'out'
        o.mkdir()
        self.t=dict(id='A',module='ModA',target='P',targets=['proof'],prefix='target P',suffix='',
                    route='direct',experimental=True,actor='worker',actor_id='native_worker',lease='lease_secret',
                    expires=time.time()+120,deps=[],context=['P : Prop'])
        self.g=dict(project='T',version='V',seq=1,paused=False,admitted=True,writer='writer',writer_id='old',nodes={})
        self.c=dict(work=str(o.parent/'legacy'),out=str(o),project='T',version='V',enabled=True,authorized=True,
                    writer_coordinated=True,downstream=True,frozen=True,frs_lower=80,hard_checks=[True]*6,
                    manager='manager',manager_id='native_manager',writer='writer',writer_id='old',experiment_writer='writer',
                    experiment_writer_id='new',workers=['worker'],worker_ids={'worker':'native_worker'},reserved_tasks=['A'],
                    manifest_file=str(o/'manifest'),handoff_file=str(o/'handoff'))
        self.freeze()
        mock=patch('dependency_graph.load',return_value=self.g)
        mock.start()
        self.addCleanup(mock.stop)
    def freeze(self,arm='C',compact=False):
        for k in ('target','prefix','suffix'):
            self.t[k+'_sha256']=p.sha(self.t[k])
        c=self.c
        manifest=dict(project='T',version='V',hostname=socket.gethostname(),arm=arm,input_sha256='a'*64,tasks=[self.t])
        if compact:
            manifest.pop('input_sha256')
            for k in ('prefix','target','suffix'):
                self.t.pop(k+'_sha256')
        writer_api.save(self.o/'manifest',manifest)
        c.update(manifest_sha256=writer_api.digest(self.o/'manifest'))
        writer_api.save(self.o/'handoff',dict(c,no_old_leases=True,isolated=True,confirmed=True,native_receipt='fixture'))
        c.update(handoff_sha256=writer_api.digest(self.o/'handoff'))
        self.r=dict(actor='manager',actor_id='native_manager',worker='worker',worker_id='native_worker',version='V',
                    manifest_sha256=c['manifest_sha256'],ids=['A'])
    def test_read_only(self):
        before={f:f.read_bytes() for f in self.o.iterdir()}
        with patch('writer_api.run',side_effect=AssertionError):
            reply=p.project(self.c,self.r)
        self.assertEqual(packed_context.unpack(reply['packet']),[dict(id='A',target='P',context=['P : Prop'])])
        self.assertEqual(before,{f:f.read_bytes() for f in self.o.iterdir()})
        self.assertEqual(p.project(self.c,dict(self.r,actor='writer',actor_id='new')),reply)
    def test_binding(self):
        for key in ['actor','actor_id','worker','worker_id','version','manifest_sha256']:
            self.assertRaises(ValueError,p.project,self.c,dict(self.r,**{key:'other'}))
        self.freeze('')
        self.assertRaises(ValueError,p.project,self.c,self.r)
    def test_compact(self):
        self.t['context']=['def localValue : Nat := 1']
        self.freeze('other',compact=True)
        self.assertEqual(packed_context.unpack(p.project(self.c,self.r)['packet'])[0]['context'],self.t['context'])
    def test_experiment_only(self):
        for k in ('experimental','blind','approved'):
            self.t[k]=False
            self.freeze()
            self.assertRaises(ValueError,p.project,self.c,self.r)
            self.t[k]=True
        self.c['authorized']=False
        self.assertRaises(ValueError,p.project,self.c,self.r)
    def test_gate(self):
        self.assertRaises(ValueError,p.project,dict(self.c,frs_lower=79),self.r)
        (self.o/'.nero15-stop').touch()
        self.assertRaises(ValueError,p.project,self.c,self.r)
    def test_private(self):
        for v in ['lease_secret','native_worker','/mnt/private/file','by exact h']:
            self.t['context']=[v]
            self.freeze()
            self.assertRaises(ValueError,p.project,self.c,self.r)
    def test_blank_target(self):
        self.t['target']='P := by'
        self.freeze()
        self.assertEqual(p.project(self.c,self.r)['status'],'ready')
        self.t['target']='P := by trivial'
        self.freeze()
        self.assertRaises(ValueError,p.project,self.c,self.r)
    def test_expired(self):
        self.t['expires']=0
        self.freeze()
        self.assertRaises(ValueError,p.project,self.c,self.r)
if __name__=='__main__': unittest.main()
