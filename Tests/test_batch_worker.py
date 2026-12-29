import contextlib,io,json,os,tempfile,unittest
from unittest.mock import patch
from pathlib import Path
import batch_worker as cli


class Client(unittest.TestCase):
    w=dict(actor='worker',actor_id='native_id',tasks={'a':'secret_lease','b':'second_lease'})
    sha='a'*64

    def test_packet(self):
        r=dict(id='a',ready=True,model_required=True,retry_of=self.sha,
               packet=dict(id='a',target='P',context=['h : P'],lease='secret_lease'),
               path='/mnt/path')
        with patch.object(cli.writer_api,'run',return_value=r):
            self.assertEqual(cli.dispatch(self.w,{},'packet',{'a':None}),
                [dict(id='a',target='P',context=['h : P'],retry_of=self.sha)])
            r['packet']['target']='echo secret_lease'
            self.assertEqual(cli.dispatch(self.w,{},'packet',{'a':None})[0]['status'],'rejected')

    def test_isolate(self):
        def run(c,a,p):
            self.assertEqual(a,'submit')
            if p['task']=='a':
                raise RuntimeError('secret_lease')
            self.assertEqual(p['retry_of'],self.sha)
            self.assertEqual(p['body'],'  exact h\n')
            return dict(stage='queued',sha256=self.sha,source='/mnt/private')
        with patch.object(cli.writer_api,'run',side_effect=run):
            rows=cli.dispatch(self.w,{},'submit',{'a':'h','b':dict(body='  exact h\n',previous_sha=self.sha)})
        self.assertEqual(rows,[dict(id='a',status='rejected'),dict(id='b',stage='queued',sha256=self.sha)])

    def test_error(self):
        r=dict(stage='math',sha256=self.sha,first_error='/mnt/tmp: error: mismatch\nsecret_lease')
        with patch.object(cli.writer_api,'run',return_value=r):
            self.assertEqual(cli.dispatch(self.w,{},'result',{'a':None})[0]['first_error'],'mismatch')
            r['stage']='infra'
            self.assertNotIn('first_error',cli.dispatch(self.w,{},'result',{'a':None})[0])

    def test_invalid(self):
        with patch.object(cli.writer_api,'run') as runner:
            cli.dispatch(self.w,{},'submit',{'bad':'x','a':dict(body='y',previous_sha='bad')})
            runner.assert_not_called()
            with self.assertRaises(ValueError):
                cli.dispatch(self.w,{},'serve',{'a':None})

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            cfg=Path(d)/'config'
            cfg.write_text('{}')
            worker=Path(d)/'worker'
            worker.write_text(json.dumps(dict(self.w,config=str(cfg))))
            worker.chmod(0o600)
            stdin=io.TextIOWrapper(io.BytesIO(b'  exact h\n'))
            with patch.object(cli.sys,'stdin',stdin), contextlib.redirect_stdout(io.StringIO()), \
                 patch.object(cli.writer_api,'run',return_value=dict(stage='queued')) as runner:
                self.assertEqual(cli.main([str(worker),'submit','a']),0)
                self.assertEqual(runner.call_args.args[2]['body'],'  exact h\n')
                worker.chmod(0o644)
                self.assertEqual(cli.main([str(worker),'result','a']),2)
