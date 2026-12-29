import tempfile,unittest,time,socket
from pathlib import Path
from unittest.mock import patch
import writer_api
from writer_api import digest,save,read

import batch_worker as cli
class Next(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.o=o=Path(tmp.name)/'out'
        o.mkdir()
        self.tasks=[dict(id=k,module=k,target='P',targets=['proof'],prefix='target P\n',suffix='',
            lean_path=[],route='direct',actor='worker',actor_id='agent',lease='lease'+k,
            expires=time.time()+300,deps=[] if k=='A' else ['A']) for k in 'AB']
        self.graph=dict(project='T',version='V',seq=1,paused=False,admitted=True,writer='writer',writer_id='old',
            nodes={k:dict(stage='queued',module=k,pending=[] if k=='A' else ['A'],flags=[]) for k in 'AB'})
        self.c=dict(work=str(o.parent/'legacy'),out=str(o),project='T',version='V',enabled=True,
            authorized=True,writer_coordinated=True,downstream=True,frozen=True,frs_lower=80,hard_checks=[True]*6,
            manager='manager',manager_id='m',writer='writer',writer_id='old',experiment_writer='writer',
            experiment_writer_id='new',workers=['worker'],worker_ids={'worker':'agent'},reserved_tasks=['A','B'],
            manifest_file=str(o/'manifest'),handoff_file=str(o/'handoff'))
        self.freeze()
        self.w=dict(actor='writer',actor_id='new')
        self.p=dict(task='A',actor='worker',actor_id='agent',lease='leaseA',body='  exact h')
        mock=patch('dependency_graph.load',return_value=self.graph)
        mock.start()
        self.addCleanup(mock.stop)
    def freeze(self):
        c=self.c
        save(self.o/'manifest',dict(project='T',version='V',hostname=socket.gethostname(),arm='isolated',tasks=self.tasks))
        c.update(manifest_sha256=digest(self.o/'manifest'))
        save(self.o/'handoff',dict(c,no_old_leases=True,isolated=True,confirmed=True,native_receipt='fixture'))
        c.update(handoff_sha256=digest(self.o/'handoff'))
    def act(self,a,p=None):
        return writer_api.run(self.c,a,p if p is not None else self.p)
    @property
    def worker(self):
        return dict(actor='worker',actor_id='agent',tasks={'A':'leaseA','B':'leaseB'})
    def advance(self,k=None,body='  exact h',**kw):
        return cli.advance(self.worker,self.c,k,dict(body=body,**kw))
    def independent(self):
        self.tasks[1]['deps']=[]
        self.graph['nodes']['B']['pending']=[]
        self.freeze()
    def test_chain(self):
        self.independent()
        self.assertEqual(self.advance()['packet']['id'],'A')
        self.assertEqual(self.advance()['status'],'redelivered')
        r=self.advance('A')
        self.assertEqual(r['submission']['stage'],'queued')
        self.assertEqual(r['packet']['id'],'B')
        x=self.advance('A')
        self.assertTrue(x['submission']['duplicate'])
        self.assertEqual(x['status'],'redelivered')
        self.assertEqual(len(writer_api.state(self.c)['events']),1)
        self.assertEqual(self.advance('B')['status'],'no_ready')
        self.assertEqual(self.advance('A')['status'],'no_ready')
    def test_dep(self):
        self.assertEqual(self.advance('A')['status'],'no_ready')
        self.assertEqual(self.advance()['status'],'no_ready')
    def test_repair(self):
        self.advance('A')
        with patch('writer_api.approved',return_value=True),patch('writer_engine.execute',return_value=dict(ok=False,kind='math',attempts=[],first_error='/tmp/s: error: mismatch')):
            self.act('once',self.w)
        p=self.advance()['packet']
        self.assertEqual(p['first_error'],'mismatch')
        self.assertEqual(self.advance('A','  exact h2',previous_sha=p['retry_of'])['submission']['stage'],'queued')
    def test_stop(self):
        self.act('stop',dict(actor='manager',actor_id='m'))
        self.assertEqual(self.advance('A'),dict(status='stopped'))
        self.assertFalse(writer_api.state(self.c)['jobs'])
    def test_identity(self):
        for w in (dict(self.worker,actor_id='other'),dict(self.worker,tasks={'A':'leaseB'}),dict(self.worker,actor='manager')):
            self.assertEqual(cli.advance(w,self.c)['status'],'rejected')
        self.graph['paused']=True
        self.assertEqual(self.advance('A')['status'],'rejected')
        self.assertFalse(writer_api.state(self.c)['jobs'])
    def test_expire(self):
        self.tasks[0]['expires']=0
        self.freeze()
        self.assertEqual(self.advance('A')['status'],'rejected')
    def test_no_leak(self):
        self.tasks[0]['target']='private agent'
        self.tasks[0]['hints']=['leaseB']
        self.freeze()
        self.assertEqual(self.advance()['status'],'blocked')
    def test_lost_ack(self):
        real=writer_api.run
        def run(c,a,p):
            x=real(c,a,p)
            if a=='submit': raise TimeoutError
            return x
        with patch.object(writer_api,'run',side_effect=run):
            r=self.advance('A')
        self.assertTrue(r['submission']['duplicate'])
        self.assertEqual(len(writer_api.state(self.c)['events']),1)
    def test_timeout_before_commit(self):
        real=writer_api.run
        calls=[]
        def run(c,a,p):
            if a=='submit':
                calls.append(a)
                if len(calls)==1: raise TimeoutError
            return real(c,a,p)
        with patch.object(writer_api,'run',side_effect=run):
            self.assertEqual(self.advance('A')['submission']['stage'],'queued')
        self.assertEqual(len(calls),2)
    def test_cursor_fault(self):
        self.independent()
        with patch.object(cli,'_offer',side_effect=OSError('secret')):
            r=self.advance('A')
        self.assertEqual(r['status'],'retry')
        self.assertEqual(r['submission']['stage'],'queued')
        self.assertEqual(self.advance('A')['packet']['id'],'B')
    def test_inflight_stop(self):
        real=writer_api.run
        def run(c,a,p):
            x=real(c,a,p)
            if a=='submit': real(c,'stop',dict(actor='manager',actor_id='m'))
            return x
        with patch.object(writer_api,'run',side_effect=run):
            r=self.advance('A')
        self.assertEqual(r['status'],'stopped')
        self.assertEqual(r['submission']['stage'],'queued')
        self.assertNotIn('packet',r)
    def test_cli(self):
        import contextlib,io,json
        config=self.o/'client-config'
        save(config,self.c)
        worker=self.o/'worker'
        save(worker,dict(self.worker,config=str(config)))
        worker.chmod(0o600)
        self.independent()
        save(config,self.c)
        for cmd,args,expected in [('pull',[],'ready'),('next',[],'redelivered'),('submit-next',['A'],'ready')]:
            stdin=io.TextIOWrapper(io.BytesIO(b'  exact h'))
            stdout=io.StringIO()
            with patch.object(cli.sys,'stdin',stdin),contextlib.redirect_stdout(stdout):
                code=cli.main([str(worker),cmd,*args])
            self.assertEqual(code,0)
            self.assertEqual(json.loads(stdout.getvalue())['status'],expected)
            self.assertNotIn('leaseA',stdout.getvalue())
            self.assertNotIn('actor',stdout.getvalue())
    def test_busy_cursor(self):
        self.advance()
        path=next((self.o/'.batch_worker').glob('*.lock'))
        with writer_api.lock(path,False):
            self.assertEqual(self.advance('A'),{'status':'retry'})
        self.assertFalse(writer_api.state(self.c)['jobs'])
    def test_busy_queue(self):
        with writer_api.lock(self.o/'.queue15.lock',False):
            self.assertEqual(self.advance(),{'status':'retry'})
        self.assertEqual(self.advance()['status'],'ready')
    def test_duplicate_conflict(self):
        self.advance('A')
        self.assertEqual(self.advance('A','  exact other')['status'],'rejected')
        self.assertEqual(len(writer_api.state(self.c)['events']),1)
    def test_strict_route(self):
        self.tasks[0]['route']='strict'
        self.freeze()
        self.assertEqual(self.advance()['status'],'no_ready')
