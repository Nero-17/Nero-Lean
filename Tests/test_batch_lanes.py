import contextlib, hashlib, io, json, tempfile, threading, time, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
import batch_lanes

class Lanes(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.writer=dict(actor='writer',actor_id='uuid')
        self.plan=dict(root=str(self.root),writer=self.writer,lanes=[])
        (self.root/'work').mkdir()
        (self.root/'writer').write_text(json.dumps(self.writer))
        for name in ('a','b'):
            out=self.root/name
            out.mkdir()
            c=dict(out=str(out),work=str(self.root/'work'),experiment_writer='writer',experiment_writer_id='uuid')
            p=out/'config'
            p.write_text(json.dumps(c))
            self.plan['lanes'].append(dict(id=name,config=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    def test_independent(self):
        barrier=threading.Barrier(2,timeout=3)
        done=threading.Event()
        counts={'a':0,'b':0}
        def once(c,*args):
            name=Path(c['out']).name
            counts[name]+=1
            if counts[name]==1:
                barrier.wait()
                if name=='b':
                    if not done.wait(3): raise RuntimeError('barrier')
                    raise RuntimeError('isolated')
                return dict(stage='pass')
            done.set()
            return dict(idle=True)
        with patch.object(batch_lanes.writer_api,'run',once):
            r=batch_lanes.run(self.plan,'drain')['lanes']
        self.assertEqual(counts,dict(a=2,b=1))
        self.assertEqual(r['b']['error'],'isolated')
        self.assertTrue(r['a']['results'][1]['idle'])
    def test_serialize(self):
        p=self.root/'a/config'
        c=batch_lanes.read(p)
        entered=threading.Event()
        release=threading.Event()
        second=threading.Event()
        def first(*args):
            entered.set()
            release.wait(3)
            return dict(idle=True)
        def next_one(*args):
            second.set()
            return dict(idle=True)
        with ThreadPoolExecutor(2) as pool:
            f=pool.submit(batch_lanes.invoke,c,p,self.writer,None,first)
            self.assertTrue(entered.wait(2))
            g=pool.submit(batch_lanes.invoke,c,p,self.writer,None,next_one)
            self.assertFalse(second.wait(.05))
            release.set()
            f.result()
            g.result()
        self.assertTrue(second.is_set())
    def test_stop(self):
        batch_lanes.run(self.plan,'stop')
        with patch.object(batch_lanes.writer_api,'run') as fn:
            self.assertTrue(batch_lanes.run(self.plan,'status')['stopped'])
            self.assertTrue(batch_lanes.run(self.plan,'drain')['lanes']['a']['results'][0]['stopped'])
            fn.assert_not_called()
    def test_original_stop(self):
        (self.root/'work/.nero14-stop').touch()
        with patch.object(batch_lanes.writer_api,'run') as fn:
            batch_lanes.run(self.plan,'once')
            fn.assert_not_called()
    def test_duplicate(self):
        self.plan['lanes'][1]=dict(self.plan['lanes'][0],id='b')
        with self.assertRaisesRegex(ValueError,'overlapping'): batch_lanes.run(self.plan,'once')
    def test_drift(self):
        self.plan['lanes'][1]['sha256']='f'*64
        with self.assertRaisesRegex(ValueError,'digest'): batch_lanes.run(self.plan,'once')
    def test_wrong_writer(self):
        self.writer['actor_id']='wrong'
        with self.assertRaisesRegex(ValueError,'writer'): batch_lanes.run(self.plan,'once')
    def test_cli(self):
        p=self.root/'a/config'
        buf=io.StringIO()
        with patch.object(batch_lanes.writer_api,'run',return_value=dict(idle=True)) as fn,contextlib.redirect_stdout(buf):
            self.assertEqual(batch_lanes.main([str(p),'once',str(self.root/'writer')]),0)
            fn.assert_called_once_with(batch_lanes.read(p),'once',self.writer,str(p))
        self.assertEqual(json.loads(buf.getvalue()),dict(idle=True))
        self.assertIn('lock_wait_s',json.loads((self.root/'a/.batch_lanes-metrics.jsonl').read_text()))
    def test_adapter(self):
        self.plan['lanes'][0]['adapter']='project'
        with self.assertRaises(KeyError): batch_lanes.run(self.plan,'once')
        with patch.object(batch_lanes.writer_api,'run',return_value=dict(idle=True)):
            r=batch_lanes.run(self.plan,'drain',{'project':lambda *a:dict(stage='unknown')})
        self.assertEqual(r['lanes']['a']['results'],[dict(stage='unknown')])
    def test_telemetry(self):
        (self.root/'a/.batch_lanes-metrics.jsonl').mkdir()
        with patch.object(batch_lanes.writer_api,'run',return_value=dict(idle=True)) as fn,contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(batch_lanes.run(self.plan,'once')['lanes']['a']['results'],[dict(idle=True)])
            self.assertEqual(fn.call_count,2)
