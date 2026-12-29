import contextlib,io,json,unittest
from unittest.mock import patch
import test_context_worker as legacy,repair_worker as v,writer_api

class Batch(unittest.TestCase):
    setUp=legacy.Batch.setUp
    freeze=legacy.Batch.freeze
    act=legacy.Batch.act
    worker=legacy.Batch.worker
    independent=legacy.Batch.independent
    test_stop=legacy.Batch.test_stop
    test_expire=legacy.Batch.test_expire
    test_gate=legacy.Batch.test_gate
    test_concurrent=legacy.Batch.test_concurrent
    def ask(self,action='pull',items=None):
        return v.execute(self.worker,self.c,action,items or {'A':None})
    def test_roles(self):
        for w in (dict(self.worker,actor_id='wrong'),dict(self.worker,actor='manager'),dict(self.worker,tasks={'A':'wrong'})):
            self.assertEqual(v.execute(w,self.c,'pull',{'A':None})['status'],'rejected')
    def test_pull(self):
        for t in self.tasks: t['context']=['h : P']
        self.independent()
        with patch('hint_library.hints',return_value=['tip']) as hints:
            r=self.ask(items={'A':None,'B':None})
            self.assertEqual(r['packet']['shared']['context'],['h : P'])
            self.assertEqual([x['id'] for x in r['packet']['items']],['A','B'])
            self.assertEqual(r['hints'],['tip'])
            hints.assert_called_once()
            self.assertNotIn('lease',str(r))
    def test_batch(self):
        self.independent()
        items={'A':'  exact h','B':{'body':'  exact f'}}
        self.assertEqual(self.ask('submit',items)['status'],'submitted')
        self.assertTrue(all(x['duplicate'] for x in self.ask('submit',items)['submitted']))
        self.assertEqual(len(writer_api.state(self.c)['events']),2)
        self.assertEqual(self.ask('repair')['status'],'no_ready')
    def test_repair(self):
        self.independent()
        self.ask('submit',{'A':'  exact h'})
        import socket
        from pathlib import Path
        from writer_api import digest,save
        src=writer_api.state(self.c)['jobs']['A']
        binary=self.o/'lean'
        binary.write_bytes(b'not executable')
        dep=self.o/'dependency'
        dep.write_bytes(b'locked')
        approval=dict(task='A',module='A',targets=['proof'],source=src['source'],sha256=src['sha256'],
                      frozen_types={'proof':'True'},witnesses={})
        save(self.o/'.nero14-policy.json',dict(enabled=True,hostname=socket.gethostname(),approved=[approval],
            version='V',lean_path=[],lean_bin=str(binary),lean_sha256=digest(binary),dependency_sha256={str(dep):digest(dep)}))
        (self.o/".nero14-policy.json").chmod(0o600)
        def bad(*args):
            args[-1].write_text('A.lean:3:2: error: type mismatch\nExpected ind\nleaseB')
            return 1
        with patch('strict_check.run',side_effect=bad):
            self.act('once',self.w)
        job=writer_api.state(self.c)['jobs']['A']
        self.assertEqual(job['stage'],'math',job)
        r=self.ask('repair',{'A':None,'B':None})
        self.assertEqual(r['status'],'ready',r)
        p,=r['packet']['items']
        self.assertEqual(p['first_error'],'3:2 type mismatch\nExpected ind')
        self.assertNotIn('retry_of',str(r))
        self.assertNotIn('leaseB',str(r))
        self.assertNotIn('/mnt',str(r))
        for path in [Path(job['out'])/'compile.log',Path(job['result']['receipt']['receipt'])]:
            raw=path.read_bytes()
            path.write_bytes(raw+b' ')
            self.assertNotIn('packet',self.ask('repair'))
            self.assertEqual(self.ask('submit',{'A':dict(body='  exact g',previous_sha=p['previous_sha'])})['status'],'partial')
            path.write_bytes(raw)
        self.assertEqual(self.ask('submit',{'A':dict(body='  exact g',previous_sha='a'*64)})['status'],'partial')
        self.assertEqual(self.ask('submit',{'A':dict(body='  exact g',previous_sha=p['previous_sha'])})['status'],'submitted')
    def test_cli(self):
        config=self.o/'config'
        writer_api.save(config,self.c)
        worker=self.o/'worker'
        writer_api.save(worker,dict(self.worker,config=str(config)))
        worker.chmod(0o600)
        for data in [b'{"A":{"body":"x","retry_of":"bad"}}',b'{"A":"x","A":"y"}',b'{"B":"q"}']:
            stdin=io.TextIOWrapper(io.BytesIO(data))
            with patch.object(v.sys,'stdin',stdin),contextlib.redirect_stdout(io.StringIO()) as buf:
                self.assertNotEqual(v.main([str(worker),'submit']),0)
                if b'retry_of' in data: self.assertIn('previous_sha',buf.getvalue())
        self.assertFalse(writer_api.state(self.c)['jobs'])

    def test_native_cli(self):
        from pathlib import Path
        import sys,sqlite3,subprocess
        self.independent()
        db=Path(self.c['work'])/'nero10-private/state.sqlite3'
        db.parent.mkdir(parents=True)
        d=dict(project='T',version='V',paused=False,v11=dict(cases={},verifier='writer'),
               v12=dict(cards={},verifier_id='old'),tasks={k:dict(state='queued',ticket=dict(output=k+'.lean')) for k in 'AB'},
               handoff12=dict(config=dict(gate=dict(hard=True,frozen=True,downstream=True,evidence='fixture',frs=80))))
        with sqlite3.connect(db) as conn:
            conn.execute('create table journal(seq integer)')
            conn.execute('create table state(data text)')
            conn.execute('insert into state values(?)',(json.dumps(d),))
        config=self.o/'config'
        writer_api.save(config,self.c)
        worker=self.o/'worker'
        writer_api.save(worker,dict(self.worker,config=str(config)))
        worker.chmod(0o600)
        def call(*args,data=None):
            result=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve().parents[1]/'nero_cli.py'),'batch',str(worker),*args],
                                  input=data,text=True,capture_output=True,timeout=8)
            self.assertEqual(result.returncode,0,result)
            return json.loads(result.stdout)
        self.assertEqual(len(call('pull','A','B')['packet']['items']),2)
        self.assertEqual(len(call('submit',data='{"A":"  exact h","B":"  exact j"}')['submitted']),2)
        self.assertEqual(call('repair','A','B')['status'],'no_ready')
