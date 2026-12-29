import tempfile,unittest,time,socket
from pathlib import Path
from unittest.mock import patch
import writer_api
from writer_api import digest,save,read

class Service(unittest.TestCase):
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
    def test_stop(self):
        self.act('stop',dict(actor='manager',actor_id='m'))
        self.assertFalse(self.act('status')['enabled'])
        self.assertRaises(ValueError,self.act,'submit')
    def test_gate(self):
        self.graph['paused']=True
        self.assertRaises(ValueError,self.act,'packet')
        self.graph['paused']=False
        self.c['frs_lower']=79
        self.assertRaises(ValueError,self.act,'submit')
    def test_batch(self):
        self.tasks[1]['deps']=[]
        self.graph['nodes']['B']['pending']=[]
        self.freeze()
        q=dict(self.p,task='B',lease='leaseB')
        items=dict(items=[self.p,q])
        self.assertEqual(len(self.act('packets',items)['items']),2)
        self.assertRaises(ValueError,self.act,'submit_batch',dict(items=[self.p,self.p]))
        self.assertRaises(ValueError,self.act,'submit_batch',dict(items=[self.p,dict(q,body='')]))
        self.assertEqual(self.act('result')['stage'],'unsubmitted')
        self.assertEqual(len(self.act('submit_batch',items)['items']),2)
        self.assertRaises(ValueError,self.act,'submit_batch',items)
    def test_lock(self):
        with writer_api.lock(self.o/'.service15.lock'):
            self.assertRaises(BlockingIOError,self.act,'once',self.w)
    def test_id(self):
        self.assertRaises(ValueError,self.act,'once',dict(self.w,actor_id='old'))
        self.assertRaises(ValueError,self.act,'submit',dict(self.p,lease='wrong'))
        self.assertRaises(ValueError,self.act,'submit',dict(self.p,task='B',lease='leaseB'))
    def test_recheck(self):
        f=self.o/'old'
        f.write_text('approved frozen fixture')
        self.graph['nodes']['A'].update(path=str(f),stage='review',sha256=digest(f))
        self.tasks[0].update(route='recheck',has_draft=True,old_sha256=digest(f))
        self.freeze()
        self.assertEqual(self.act('submit',dict(self.p,body=''))['sha256'],digest(f))
    def test_submit(self):
        self.assertTrue(self.act('packet')['ready'])
        self.assertFalse(self.act('submit')['duplicate'])
        self.assertTrue(self.act('submit')['duplicate'])
        self.assertRaises(ValueError,self.act,'submit',dict(self.p,body='  exact other'))
        self.assertEqual(self.act('once',self.w)['awaiting_policy'],['A'])
    def test_math(self):
        self.act('submit')
        with patch('writer_api.approved',return_value=True),patch('writer_engine.execute',return_value=dict(ok=False,kind='math',attempts=[],first_error='test')):
            self.assertTrue(self.act('once',self.w)['model_retry'])
        self.assertEqual(self.act('result')['stage'],'math')
        self.assertEqual(self.act('status')['ready'],['A'])
        retry=self.act('packet')['retry_of']
        self.assertNotIn('source',self.act('result'))
        self.assertFalse(self.act('submit',dict(self.p,retry_of=retry,body='  exact repair'))['duplicate'])
    def test_isolated(self):
        self.tasks[0].update(experimental=True,module='Fresh')
        self.freeze()
        self.assertRaises(ValueError,self.act,'packet')
        self.graph['nodes'].pop('A')
        self.assertTrue(self.act('packet')['ready'])
        self.graph['nodes']['B']['module']='Fresh'
        self.assertRaises(ValueError,self.act,'submit')
    def test_fallback(self):
        self.tasks[0]['route']='final'
        self.freeze()
        self.assertEqual(self.act('packet')['fallback'],'native14')
        self.assertRaises(ValueError,self.act,'submit')
    def test_pass(self):
        self.act('submit')
        def engine(spec):
            r=dict(spec,actual_sha256=spec['sha256'],declaration_verified=True,ok=True,receipt=str(self.o/'receipt'))
            save(self.o/'receipt',r)
            return dict(ok=True,kind='pass',attempts=[],receipt=r)
        with patch('writer_api.approved',return_value=True),patch('writer_engine.execute',side_effect=engine):
            self.assertEqual(self.act('once',self.w)['next'],['B'])
        self.assertEqual(self.act('status')['ready'],['B'])
        save(self.o/'receipt',{})
        self.assertEqual(self.act('status')['ready'],[])

    def manager_stop(self):
        return self.act('stop',dict(actor='manager',actor_id='m'))

    def test_idle_stop(self):
        with patch('writer_api.time.sleep',side_effect=lambda _:self.manager_stop()) as snooze:
            r=self.act('serve',self.w)
        self.assertTrue(r['stopped'])
        self.assertTrue(r['last']['idle'])
        self.assertEqual(snooze.call_count,1)
        self.assertTrue(self.act('serve',self.w)['stopped'])

    def test_stop_during_snapshot_cli(self):
        import contextlib,io,json
        cfg=self.o/'cfg'
        inp=self.o/'writer'
        save(cfg,self.c)
        save(inp,self.w)
        def snapshot(*_):
            self.manager_stop()
            return self.graph
        output=io.StringIO()
        with patch('dependency_graph.load',side_effect=snapshot),patch('writer_api.once') as dispatch,contextlib.redirect_stdout(output):
            self.assertEqual(writer_api.main([str(cfg),'serve',str(inp)]),0)
        dispatch.assert_not_called()
        self.assertTrue(json.loads(output.getvalue())['stopped'])

    def test_stop_before_claim(self):
        self.act('submit')
        def external(*_):
            (self.o/'.nero14-stop').touch()
            return True
        with patch('writer_api.approved',side_effect=external),patch('writer_engine.execute') as execute:
            self.assertTrue(self.act('serve',self.w)['stopped'])
        execute.assert_not_called()
        self.assertEqual(self.act('result')['stage'],'queued')

    def test_stop_during_verification(self):
        self.act('submit')
        def finish(spec):
            self.manager_stop()
            r=dict(spec,ok=True,declaration_verified=True,actual_sha256=spec['sha256'],receipt=str(self.o/'drained'))
            save(self.o/'drained',r)
            return dict(kind='pass',ok=True,receipt=r,attempts=[])
        with patch('writer_api.approved',return_value=True),patch('writer_engine.execute',side_effect=finish) as execute:
            r=self.act('serve',self.w)
        self.assertTrue(r['stopped'])
        self.assertEqual(r['last']['stage'],'pass')
        self.assertEqual(r['last']['next'],[])
        self.assertEqual(execute.call_count,1)
        result=self.act('result',dict(self.w,task='A'))
        self.assertEqual(result['receipt_sha256'],digest(self.o/'drained'))
        self.assertEqual([e['action'] for e in writer_api.state(self.c)['events']],['submit','running','pass'])

    def test_failure_and_stop(self):
        self.act('submit')
        def fail(*_):
            self.manager_stop()
            raise OSError('test fault')
        with patch('writer_api.approved',return_value=True),patch('writer_engine.execute',side_effect=fail):
            result=self.act('serve',self.w)
        self.assertEqual(result['last']['stage'],'infra')
        self.assertEqual(result['last']['first_error'],'test fault')
        self.assertEqual(self.act('result')['stage'],'infra')

    def test_stop_does_not_mask_read_error(self):
        def bad(*_):
            self.manager_stop()
            raise OSError('snapshot fault')
        with patch('dependency_graph.load',side_effect=bad):
            self.assertRaisesRegex(OSError,'snapshot fault',self.act,'serve',self.w)

    def test_no_false_success_gate(self):
        self.graph['admitted']=False
        self.assertRaisesRegex(ValueError,'admission closed',self.act,'serve',self.w)
        self.graph['admitted']=True
        Path(self.c['handoff_file']).write_text('{}')
        self.assertRaisesRegex(ValueError,'admission closed',self.act,'serve',self.w)

    def test_config_change_no_stop(self):
        cfg=self.o/'cfg'
        save(cfg,dict(self.c,enabled=False))
        self.assertRaisesRegex(ValueError,'configuration changed',writer_api.run,self.c,'serve',self.w,cfg)

    def test_lease_gate_is_separate(self):
        self.tasks[0]['expires']=time.time()-5
        self.freeze()
        self.assertTrue(self.act('status')['enabled'])
        self.assertFalse(self.act('status')['ready'])
        self.assertRaisesRegex(ValueError,'not ready',self.act,'packet')

    def test_service_separate_process(self):
        import subprocess,sys,json
        cfg=self.o/'cfg'
        inp=self.o/'writer'
        save(cfg,self.c)
        save(inp,self.w)
        save(self.o/'graph',self.graph)
        code="""import bootstrap,sys,time,writer_api,dependency_graph
from pathlib import Path
o=Path(sys.argv[1])
def snapshot(*args):
    (o/'reading').touch()
    end=time.monotonic()+10
    while not (o/'.nero15-stop').exists() and time.monotonic()<end: time.sleep(.01)
    return writer_api.read(o/'graph')
dependency_graph.load=snapshot
sys.exit(writer_api.main([str(o/'cfg'),'serve',str(o/'writer')]))"""
        cmd=[sys.executable,'-B','-c',code,str(self.o)]
        cwd=Path(__file__).resolve().parents[1]
        with subprocess.Popen(cmd,cwd=cwd,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            end=time.monotonic()+8
            while not (self.o/'reading').exists() and time.monotonic()<end and proc.poll() is None:
                time.sleep(.01)
            self.assertTrue((self.o/'reading').exists())
            with self.assertRaises(BlockingIOError):
                with writer_api.lock(self.o/'.service15.lock',False): pass
            self.manager_stop()
            out,err=proc.communicate(timeout=12)
            self.assertEqual(proc.returncode,0,(out,err))
            self.assertTrue(json.loads(out)['stopped'])
        with writer_api.lock(self.o/'.service15.lock',False): pass
        self.assertTrue((self.o/'.nero15-stop').exists())
        self.assertRaises(ValueError,self.act,'submit')
        reread=subprocess.run(cmd,cwd=cwd,text=True,capture_output=True,timeout=10)
        self.assertEqual(reread.returncode,0,reread.stderr)
        self.assertTrue(json.loads(reread.stdout)['stopped'])
        self.assertFalse((self.o/'queue15.json').exists())
