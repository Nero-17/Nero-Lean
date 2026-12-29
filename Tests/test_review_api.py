import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import review_api

class Test14(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(d.cleanup)
        r=Path(d.name)
        self.c=dict(project='P',version='V',work=str(r/'old'),out=str(r/'out'),manager='m',writer='w',
            workers=['a','b'],enabled=True,authorized=True,frs_lower=80,hard_checks=[True]*6,
            writer_coordinated=True,frozen=True,downstream=True,reserved_tasks=['x'])
        self.c.update(manager_id='mid',writer_id='old',experiment_writer='w',experiment_writer_id='wid',worker_ids={'a':'aid','b':'bid'})
        (r/'out').mkdir()
        hf=r/'out'/'handoff.json'
        hf.write_text(review_api.json.dumps(dict(self.c,no_old_leases=True,confirmed=True,isolated=True,native_receipt='test')))
        self.c.update(handoff_file=str(hf),handoff_sha256=review_api.digest(hf))
        self.g=dict(project='P',version='V',writer='w',writer_id='old',admitted=True,paused=False,seq=1,
            nodes={'x':dict(stage='queued',sha256='',imports=[],flags=[],kind='lemma',pending=[],ready=True,module='X',acceptance=[],priority=1),
                   'y':dict(stage='queued',sha256='',imports=[],flags=[],kind='lemma',pending=['x'],ready=False,module='Y',acceptance=['x'],priority=0)})
        mocked=patch('review_api.dependency_graph.load',return_value=self.g)
        mocked.start()
        self.addCleanup(mocked.stop)
        self.p=dict(task='x',actor='a')
        self.r=r/'out'
    def act(self,a,**kw):
        kw.setdefault('actor_id',kw.get('actor','a')+'id')
        return review_api.run(self.c,a,{**self.p,**kw})
    def claim(self):
        self.p['lease']=self.act('claim')['result']['lease']
    def test_read(self):
        self.assertEqual(self.act('plan'),['x'])
        self.assertTrue(self.act('status')['enabled'])
        self.assertFalse((self.r/'experiment14.json').exists())
    def test_gates(self):
        self.c['frs_lower']=79.99
        self.assertRaises(ValueError,self.claim)
        self.c['frs_lower']=80
        self.g['paused']=True
        self.assertRaises(ValueError,self.claim)
    def test_handoff(self):
        self.assertRaises(ValueError,self.act,'claim',actor_id='wrong')
        self.g['writer_id']='foreign'
        self.assertFalse(self.act('status')['enabled'])
        self.g['writer_id']='old'
        Path(self.c['handoff_file']).write_text('{}')
        self.assertRaises(ValueError,self.claim)
    def test_stop(self):
        self.claim()
        self.act('pause',actor='m')
        self.assertRaises(ValueError,self.act,'start',evidence='a')
        self.assertRaises(ValueError,self.act,'resume',actor='m')
        self.act('resume',actor='m',user_authorization='fixture')
        self.act('release',actor='m',reconciled=True)
        self.claim()
    def test_lease(self):
        self.claim()
        self.assertRaises(ValueError,self.act,'claim',actor='b')
        self.assertRaises(ValueError,self.act,'start',lease='x',evidence='r')
        self.g['nodes']['x']['ready']=False
        self.assertRaises(ValueError,self.act,'start',evidence='r')
    def flow(self,ok):
        self.claim()
        self.act('start',evidence='fixture')
        f=self.r/'X.lean'
        f.write_bytes(b'')
        self.act('deliver',source=str(f),sha256=review_api.digest(f))
        def check(spec):
            receipt=self.r/'receipt.json'
            r=dict(spec,declaration_verified=ok,ok=ok,status='passed' if ok else 'failed',actual_sha256=review_api.digest(f),receipt=str(receipt))
            receipt.write_text(review_api.json.dumps(r))
            return r
        with patch('strict_check.check',side_effect=check):
            return self.act('verify',actor='w',spec=dict(project_root=str(self.r)))
    def test_failure(self):
        self.assertEqual(self.flow(False)['event']['isolated'],['x','y'])
        self.assertRaises(ValueError,self.act,'review',actor='m',ok=True,evidence='fixture')
    def test_review(self):
        self.flow(True)
        self.assertRaises(ValueError,self.act,'review',ok=True,evidence='fixture')
        self.act('review',actor='m',ok=True,evidence='fixture')
        self.assertEqual(self.act('metrics')['accepted'],1)
        self.assertIsNone(self.act('metrics')['total_tokens'])
    def test_recheck(self):
        src=self.r.parent/'oldfile'
        src.write_bytes(b'')
        self.g['nodes']['x'].update(stage='review',path=str(src),sha256=review_api.digest(src))
        self.flow(True)
        e=self.act('review',actor='m',ok=True,evidence='test')['event']
        self.assertEqual(e['mode'],'recheck')
        self.assertEqual(e['unlocked'],['y'])
        self.assertEqual(self.act('plan'),['y'])
        self.assertEqual(self.g['nodes']['x']['stage'],'review')
        self.assertEqual(len(self.act('reconnect')['items']),1)
        (self.r/'X.lean').write_bytes(b'drift')
        self.assertEqual(self.act('plan'),[])
    def test_gold(self):
        self.assertEqual(review_api.gold_conflicts(self.c,self.g,dict(alerts=['x'])),['x','y'])
        self.assertEqual(review_api.gold_conflicts(self.c,self.g,dict(conflicts={'y':'bad'})),['y'])
    def test_compare(self):
        a=dict(version='V',input_sha256='x',resources='r',criteria='C',window_seconds=60,start=0,events=[])
        self.assertEqual(review_api.compare(dict(v13=a,v14=a))['v14']['accepted'],0)
        self.assertRaises(ValueError,review_api.compare,dict(v13=a,v14=dict(a,window_seconds=30)))
