import tempfile,unittest,time,socket
from pathlib import Path
from unittest.mock import patch
import writer_api
from writer_api import digest,save,read

import batch_worker as cli
import context_worker as v, packed_context, json, io, contextlib
class Batch(unittest.TestCase):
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
    def ask(self,action='pull',items=None,**kw):
        return v.execute(self.worker,self.c,action,items or {'A':None},**kw)
    def test_pull(self):
        r=self.ask(items={'A':None,'B':None})
        self.assertEqual([x['id'] for x in r['packet']['items']],['A'])
        self.assertNotIn('lease',str(r))
    def test_submit(self):
        self.independent()
        items={'A':'  exact h'}
        r=self.ask('submit',items)
        self.assertEqual(r['submitted'][0]['stage'],'queued')
        self.assertEqual(r['packet']['items'][0]['id'],'B')
        self.assertTrue(self.ask('submit',items)['submitted'][0]['duplicate'])
        self.assertEqual(len(writer_api.state(self.c)['events']),1)
        self.assertEqual(self.ask('submit',{'A':'  exact j'})['status'],'partial')
    def test_repair(self):
        self.ask('submit',{'A':'  exact h'})
        with patch('writer_api.approved',return_value=True),patch('writer_engine.execute',return_value=dict(ok=False,kind='math',attempts=[],first_error='/mnt/secret/M.lean:3:2: error: type mismatch')):
            self.act('once',self.w)
        p=self.ask('repair')['packet']['items'][0]
        self.assertIn('type mismatch',p['first_error'])
        self.assertNotIn('/mnt',str(p))
        r=self.ask('submit',{'A':dict(body='  exact h2',previous_sha=p['retry_of'])})
        self.assertEqual(r['submitted'][0]['stage'],'queued')
        self.assertEqual(self.ask('repair'),dict(status='no_ready',next='wait'))
    def test_known(self):
        self.tasks[0]['context']=['h : P']
        self.freeze()
        h=packed_context.context_digest(['h : P'])
        self.assertNotIn('base',self.ask(known=h)['packet'])
        self.assertEqual(self.ask(known=h)['packet']['base'],h)
        self.assertNotIn('base',self.ask()['packet'])
        self.assertNotIn('base',self.ask(known='a'*64)['packet'])
    def test_stop(self):
        self.act('stop',dict(actor='manager',actor_id='m'))
        self.assertEqual(self.ask('submit',{'A':'  exact h'})['status'],'stopped')
        self.assertFalse(writer_api.state(self.c)['jobs'])
    def test_expire(self):
        self.tasks[0]['expires']=0
        self.freeze()
        self.assertEqual(self.ask()['status'],'rejected')
    def test_roles(self):
        for w in (dict(self.worker,actor_id='wrong'),dict(self.worker,actor='manager'),dict(self.worker,tasks={'A':'wrong'})):
            self.assertEqual(v.execute(w,self.c,'pull',{'A':None})['status'],'rejected')
    def test_concurrent(self):
        with writer_api.lock(self.o/'.queue15.lock',False):
            self.assertEqual(self.ask()['status'],'retry')
    def test_gate(self):
        self.graph['paused']=True
        self.assertEqual(self.ask()['status'],'rejected')
    def test_cli(self):
        config=self.o/'config'
        save(config,self.c)
        worker=self.o/'worker'
        save(worker,dict(self.worker,config=str(config)))
        worker.chmod(0o600)
        stdin=io.TextIOWrapper(io.BytesIO(b'{"A":"  exact h"}'))
        with patch.object(v.sys,'stdin',stdin),contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(v.main([str(worker),'submit']),0)
        self.assertEqual(json.loads(buf.getvalue())['submitted'][0]['stage'],'queued')
    def test_split(self):
        for t in self.tasks: t['target']='x'*300
        self.independent()
        r=self.ask(items={'A':None,'B':None},max_bytes=512)
        self.assertEqual(r['packet']['deferred'],['B'])
