import unittest,tempfile,time,json,socket,os,io,contextlib
from pathlib import Path
from unittest.mock import patch
import feedback_router as fb,writer_api
from writer_api import digest,save,read

class Batch(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.o=o=Path(tmp.name)/'out'
        o.mkdir()
        self.tasks=[dict(id=k,module=k,target='P',targets=['proof'],prefix='theorem P',suffix='',
            lean_path=[],route='direct',actor='worker',actor_id='actor-00001',lease='privatelease'+k,
            expires=time.time()+300,deps=[]) for k in 'ABCDE']
        self.graph=dict(project='T',version='V',seq=1,paused=False,admitted=True,writer='writer',writer_id='old',
            nodes={k:dict(stage='queued',module=k,pending=[],flags=[]) for k in 'ABCDE'})
        self.c=dict(work=str(o.parent/'legacy'),out=str(o),project='T',version='V',enabled=True,
            authorized=True,writer_coordinated=True,downstream=True,frozen=True,frs_lower=80,hard_checks=[True]*6,
            manager='manager',manager_id='m',writer='writer',writer_id='old',experiment_writer='writer',
            experiment_writer_id='new',workers=['worker'],worker_ids={'worker':'actor-00001'},reserved_tasks=list('ABCDE'),
            manifest_file=str(o/'manifest'),handoff_file=str(o/'handoff'))
        self.f=o/'worker'
        self.w=dict(actor='worker',actor_id='actor-00001',tasks={t['id']:t['lease'] for t in self.tasks},config=str(o/'config'))
        save(self.f,self.w)
        self.f.chmod(0o600)
        self.freeze()
        m=patch('dependency_graph.load',return_value=self.graph)
        m.start()
        self.addCleanup(m.stop)
    def freeze(self):
        c=self.c
        save(self.o/'manifest',dict(project='T',version='V',hostname=socket.gethostname(),arm='isolated',tasks=self.tasks))
        c.update(manifest_sha256=digest(self.o/'manifest'))
        save(self.o/'handoff',dict(c,no_old_leases=True,isolated=True,confirmed=True,native_receipt='fixture'))
        c.update(handoff_sha256=digest(self.o/'handoff'))
        save(self.o/'config',c)
    def job(self,k,stage,msg='Unknown identifier `x`',**kw):
        src=self.o/(k+'.lean')
        src.write_text('mock')
        rec=self.o/(k+'.json')
        ok=stage=='pass'
        r=dict(task=k,version='V',actual_sha256=digest(src),source=str(src),sha256=digest(src),
            module=k,targets=['proof'],receipt=str(rec),ok=ok,status='passed' if ok else 'failed',declaration_verified=ok,
            first_error='' if ok else str(src)+':9:5: error(lean.unknownIdentifier): '+msg,steps=[dict(stage='compile',rc=1)])
        save(rec,r)
        j=dict(actor='worker',actor_id='actor-00001',stage=stage,source=str(src),sha256=digest(src),
           receipt=str(rec),receipt_sha256=digest(rec),mode='production',result=dict(ok=ok,kind=stage,receipt=r,
           attempts=[dict(kind=stage,receipt=str(rec),receipt_sha256=digest(rec))]))
        j.update(kw)
        s=writer_api.state(self.c)
        s['jobs'][k]=j
        save(self.o/'queue15.json',s)
    def call(self,*args):
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            rc=fb.main([str(self.f),*args])
        return rc,json.loads(out.getvalue())
    def test_mixed_read_only(self):
        for k,stage in zip('ABCDE',['pass','math','infra','queued','running']): self.job(k,stage)
        before={f.name:digest(f) for f in self.o.iterdir()}
        rc,r=self.call(*'ABCDE')
        self.assertEqual(r['passed'],dict(count=1,ids=['A']))
        self.assertEqual(r['repair'][0]['first_error'],'9:5 Unknown identifier `x`')
        self.assertEqual(r['writer'],['C','D'])
        self.assertEqual(r['pending'],['E'])
        self.assertNotIn(str(self.o),str(r))
        self.assertNotIn('actor-00001',str(r))
        self.assertEqual(before,{f.name:digest(f) for f in self.o.iterdir()})
    def test_timeout(self):
        self.job('A','running')
        rc,r=self.call('A','--wait','0.01')
        self.assertEqual((rc,r['status'],r['pending']),(1,'timeout',['A']))
    def test_drained(self):
        self.job('A','running')
        with patch('feedback_router.time.sleep',side_effect=lambda _:self.job('A','pass')):
            rc,r=self.call('--wait','2','A')
        self.assertEqual(r['next'],'done')
    def test_stop(self):
        self.job('A','running')
        with patch('feedback_router.time.sleep',side_effect=lambda _:(self.o/'.nero15-stop').touch()):
            self.assertEqual(self.call('A','--wait','3'),(1,dict(status='stopped',next='stop')))
    def test_lease(self):
        self.tasks[0]['expires']=time.time()-10
        self.freeze()
        self.job('A','math')
        self.assertEqual(self.call('A')[1]['writer'],['A'])
        self.w['tasks']['A']='forged'
        save(self.f,self.w)
        self.f.chmod(0o600)
        self.assertEqual(self.call('A')[0],2)
    def test_drift(self):
        self.job('A','pass')
        (self.o/'A.json').write_text('{}')
        self.assertEqual(self.call('A')[1]['writer'],['A'])
        self.graph['version']='wrong'
        self.assertEqual(self.call('A')[0],2)
    def test_privacy(self):
        for msg in ['Unknown identifier /private/data','Unknown identifier privateleaseB','Unknown identifier actor-00001',
                    'Unknown identifier C:\\Users\\foo','Unknown identifier root@host','Unknown identifier api_key=alpha',
                    'Unknown identifier abcdef1234567890abcdef1234567890','Unknown identifier https://example.org/',
                    'Unknown identifier Bearer foobar','Unknown identifier \u202etest']:
            self.job('A','math',msg)
            r=self.call('A')[1]
            self.assertEqual(r['writer'],['A'],msg)
            self.assertFalse(r['repair'])
    def test_not_retryable(self):
        self.job('A','math',history=[{},{}])
        self.job('B','math',mode='recheck')
        self.job('C','contract')
        self.job('D','audit')
        self.assertEqual(self.call(*'ABCDE')[1]['writer'],list('ABCDE'))
    def test_bad_args(self):
        for args in [('A','A'),('A','--wait','nan'),('A','--wait','-1'),('privateleaseA',),('a/b',),()]:
            self.assertEqual(self.call(*args),(2,dict(status='rejected',next='writer')))
        self.f.chmod(0o644)
        self.assertEqual(self.call('A')[0],2)
    def test_waiting_drift(self):
        self.job('A','running')
        with patch('feedback_router.time.sleep',side_effect=lambda _:save(self.o/'config',dict(self.c,version='changed'))):
            self.assertEqual(self.call('A','--wait','5')[0],2)

if __name__=='__main__':unittest.main()
