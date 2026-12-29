import json,hashlib,sys,tempfile,unittest,sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
import queue_publisher,observe_feed,queue_store
class Tests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve()
    def call(self,op,**kw):
        return queue_publisher.staff(self.root,dict(op=op,group='g',ack='received',**kw))
    def test_parallel(self):
        self.call('add',tasks={str(i):'g' for i in range(170)})
        with ThreadPoolExecutor(12) as pool:
            leases=list(pool.map(lambda i:self.call('claim',agent=str(i))['lease'],range(160)))
        self.assertEqual(len({r[0] for r in leases if r}),150)
        self.assertEqual(self.call('status')['leases'],150)
    def test_roll(self):
        self.call('add',tasks=dict(a='g',b='g',c='g'))
        a=self.call('claim',agent='1')
        self.assertEqual(a['next'],['b','c'])
        arg=dict(agent='1',id='a',token=a['lease'][1])
        self.assertEqual(self.call('deliver',evidence='draft',**arg)['lease'][0],'b')
        with self.assertRaises(ValueError):self.call('beat',**arg)
    def test_loss(self):
        self.call('add',tasks=dict(a='g'))
        with patch('queue_publisher.time.time',return_value=100):self.call('claim',agent='A')
        self.assertIsNone(self.call('claim',agent='B')['lease'])
        self.assertTrue(self.call('status')['review'])
        self.call('resolve',id='a',decision='requeue',evidence='stopped')
        self.assertTrue(self.call('claim',agent='B')['lease'])
    def test_delta(self):
        m=dict(version=1,project='q',toolchain='t',environment='e',adapter='a',build_args=[],modules={})
        hist={}
        def plan():return queue_publisher.plan(self.root,dict(manifest=m,manifest_sha256=queue_publisher.digest(m),history=hist))
        def put(name,data):
            (self.root/name).write_bytes(data)
            return hashlib.sha256(data).hexdigest()
        for k,deps in [('A',[]),('B',['A']),('C',[])]:
            m['modules'][k]=dict(source=k,sha256=put(k,b'source'),imports=deps)
        fp=plan()['fingerprints']
        for k,row in m['modules'].items():
            r=dict(id=k,ok=True,rc=0,artifact=k+'.out',artifact_sha256=put(k+'.out',b'object'),
                imports={d:hist[d]['sha256'] for d in row['imports']},fingerprint=fp[k])
            hist[k]=dict(receipt=k+'.json',sha256=put(k+'.json',json.dumps(r).encode()))
        self.assertFalse(plan()['recheck'])
        put('A.out',b'corrupt')
        self.assertEqual(plan()['reuse'],['C'])
        m['environment']='other'
        self.assertFalse(plan()['reuse'])
        m['modules']['A']['imports']=['B']
        with self.assertRaises(ValueError):plan()
    def test_spool(self):
        self.pin='p'
        self.check=lambda:None
        q=queue_store.Queue(self.root/'jobs','P','R')
        self.request=lambda x:dict(submitted=q.submit_many(x['submit']))
        folder=self.root/'inbox8'
        queue_publisher.inbox(self)
        raw=json.dumps(dict(version=1,review='p',jobs=[dict(id='a',payload={})])).encode()
        path=folder/(hashlib.sha256(raw).hexdigest()+'.json')
        for i in range(2):
            path.write_bytes(raw)
            queue_publisher.inbox(self)
        self.assertEqual(q.stats()['ready'],1)
        path.write_bytes(b'corrupt')
        queue_publisher.inbox(self)
        self.assertTrue(path.with_suffix('.reject').exists())
    def test_site(self):
        p=self.root/'wave1.tgz'
        p.write_bytes(b'data')
        head='file\tsha256\n'
        (self.root/'packages-ready.tsv').write_text(head+'wave1.tgz\t'+hashlib.sha256(b'data').hexdigest()+'\n')
        (self.root/'transfer-ready.tsv').write_text(head)
        self.assertEqual(observe_feed.scan('WAVE',self.root)['stage'],'transfer')
        p.write_bytes(b'bad')
        self.assertTrue(observe_feed.scan('WAVE',self.root)['conflicts'])
    def test_gate(self):
        with self.assertRaises(ValueError):
            queue_publisher.command({},dict(op='claim'),lambda s:dict(action='paper'))
    def test_ticket(self):
        from repair_feed import prepare
        w=self.root/'work'
        q=w/'queue'
        q.mkdir(parents=True)
        (q/'batchX1.tgz').write_bytes(b'data')
        (self.root/'x.lean').write_bytes(b'fixture')
        h=hashlib.sha256(b'fixture').hexdigest()
        (q/'batchX1.tsv').write_text('x\tx.lean\t'+h+'\n')
        (q/'check-X1.json').write_text('{"batch":"X1","errors":[]}')
        (q/'batchX1logs').mkdir()
        (q/'batchX1logs/receipt').write_text('x.lean 1 False 1 '+h)
        self.assertEqual(len(prepare('QUEUE',w)['tickets']),1)
        (self.root/'x.lean').write_bytes(b'changed')
        self.assertIn('x',prepare('QUEUE',w)['deferred'])
        (q/'batchY2.tgz').write_bytes(b'data')
        with self.assertRaises(ValueError):prepare('QUEUE',w)
if __name__=='__main__':unittest.main()
