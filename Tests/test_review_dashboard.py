import unittest,json,tempfile
from pathlib import Path
from review_dashboard import render

class Desk(unittest.TestCase):
    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            g=dict(project='Q',version='v',seq=1,nodes={})
            self.assertIsNone(render(g,out,[])['resources'])
            g['nodes']['a']=dict(kind='proof',module='<script>alert(1)',path='p',stage='queued',sha256='a'*64,ready=True)
            self.assertEqual(render(g,out,[])['mode'],'observe')
            self.assertIn('只读观察模式',(out/'index.html').read_text())
            self.assertIsNone(json.loads((out/'desk.json').read_text())['accepted'])
            events=[dict(action=s,actor=a,task='a',sha256='a'*64,ts=1,ok=True) for s,a in [('deliver','A'),('verify','B'),('review','C')]]
            def card():
                render(g,out,events)
                return json.loads((out/'cards.json').read_text())['cards'][0]
            self.assertTrue(card()['independent_actor'])
            self.assertNotIn('<script>alert',(out/'index.html').read_text())
            self.assertEqual(json.loads((out/'research/gaps.json').read_text())['gaps'][0]['file'],'p')
            events[-1]['actor']='A'
            self.assertFalse(card()['independent_actor'])
            events[1]['sha256']='b'*64
            self.assertEqual(card()['evidence'],'已交稿')
            events[1]['sha256']='a'*64
            events[1]['ok']=False
            self.assertEqual(card()['evidence'],'验算失败')

    def test_live(self):
        import hashlib, threading, http.client, review_dashboard
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            out=root/'desk'
            src=root/'a.lean'
            src.write_text('<script>test</script>')
            digest=hashlib.sha256(src.read_bytes()).hexdigest()
            node=dict(kind='join',stage='review',module='A',path=str(src),sha256=digest)
            g=dict(project='Q',version='v',seq=1,nodes={'a':node})
            r=root/'receipt.json'
            r.write_text(json.dumps(dict(task='a',version='v',module='A',sha256=digest,actual_sha256=digest,ok=True)))
            node.update(receipt=str(r),receipt_sha=hashlib.sha256(r.read_bytes()).hexdigest())
            pages,tick=review_dashboard.publish(out,g,[],root)
            items=[x for x in pages if x.startswith('/item/')]
            self.assertEqual(len(items),2)
            self.assertIn(b'&lt;script&gt;',pages[items[0]][1])
            src.write_text('changed')
            r.write_text('{}')
            fresh,_=review_dashboard.publish(out,g,[],root,tick)
            self.assertFalse(any(x.startswith('/item/') for x in fresh))
            with review_dashboard.local_server(0,pages) as srv:
                self.assertEqual(srv.server_address[0],'127.0.0.1')
                t=threading.Thread(target=srv.serve_forever,daemon=True)
                t.start()
                try:
                    for path,status in [('/',200),('/a.lean',404),('/../receipt.json',404),(items[0],200)]:
                        c=http.client.HTTPConnection(*srv.server_address,timeout=3)
                        c.request('GET',path)
                        res=c.getresponse()
                        self.assertEqual(res.status,status)
                        res.read()
                        c.close()
                finally:
                    srv.shutdown()
                    t.join()
            stop=threading.Event()
            def take():
                stop.set()
                return g,[]
            self.assertEqual(review_dashboard.live(out,take,root,0,1,stop)['updates'],1)
            (out/'.review_dashboard-stop').touch()
            self.assertEqual(review_dashboard.live(out,take,root,0)['updates'],0)

    def test_usage(self):
        from review_dashboard import usage14
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'experiment').mkdir()
            p=root/'experiment/usage14.json'
            row=dict(session_id='test',task_started='2026-12-23T10:10:00Z',task_complete='2026-12-23T10:11:00Z',token_count_at='2026-12-23T10:10:59Z',total_token_usage=dict(input_tokens=6,cached_input_tokens=1,cache_write_input_tokens=0,output_tokens=4,reasoning_output_tokens=2,total_tokens=10))
            p.write_text(json.dumps(dict(project='Q',v13=row,v14={**row,'task_complete':None})))
            self.assertEqual(usage14(root/'state','Q')['v13']['total_tokens'],10)
            self.assertEqual(usage14(root/'state','Q')['v14'],'未知')
            self.assertEqual(usage14(root/'state','P')['v13'],'未知')
