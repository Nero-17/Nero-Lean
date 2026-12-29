import json,hashlib,tempfile,unittest
from unittest.mock import patch
from pathlib import Path
import native_ledger,handoff_api

class Hierarchy(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work=Path(tmp.name)/"work"
        self.work.mkdir()
        self.cfg=self.work/"input.json"
        self.cfg.write_text(json.dumps(dict(project="test",version="v",gate=dict(frs=80,hard=True,frozen=True,downstream=True,evidence="real"),tasks=[])))
        self.lead="/root/L"
        self.sub=self.lead+"/S"
        self.a=self.sub+"/a"
        self.worker="/root/w"
        self.m=dict(project="test",version="v",owner="o",host="sim",verifier="/root/verifier",
            groups={g:dict(section="s",subsection=g,lead=self.lead,sublead=self.sub,author=self.a) for g in ("g","h")})
        self.ev("init")
        self.ev("enable11",mapping=self.m)
    def ev(self,op,actor="/root",**kw):
        return native_ledger.run(self.cfg,[dict(op=op,owner="o",version="v",actor=actor,**kw)])
    def split(self,*ids,parent=None,actor=None,dep=None):
        return self.ev("split11",actor or self.a,group="h",reviewed=True,source="p.1",parent=parent,
            tasks=[dict(id=k,group="h",task="prove "+k,target=k,hints="a",inputs="b",acceptance="c",output="work/"+k+".lean",deps=dep or []) for k in ids])
    def pool(self):
        return self.ev("pool11",native_checked=True,members=[dict(worker=self.worker,groups=["g","h"])])
    def state(self):
        return handoff_api.snapshot(self.cfg)
    def file(self,k,content=b"data"):
        (self.work/(k+".lean")).write_bytes(content)
        self.h=hashlib.sha256(content).hexdigest()
        return "work/"+k+".lean#"+self.h
    def submit(self):
        self.split("a")
        self.split("b",parent="a")
        self.split("c",dep=["b"])
        p=self.pool()["offers"][0]
        self.assertEqual(p["sequence"][0]["group"],"h")
        args=dict(worker=self.worker,lease=p["lease"],id="b")
        self.ev("start",**args)
        self.ev("submit",**args,evidence=self.file("b"))
        self.assertEqual(native_ledger.available(self.state()),[])
    def reflect(self,ok):
        r=dict(sha256=self.h,module="b",source="work/b.lean",ok=ok,receipt="test",batch="1")
        with patch("batch_receipts.collect",return_value=[r]):
            return self.ev("collect11",host="sim",batch="1")
    def review(self,actor):
        return self.ev("return11",actor,id="b",sha256=self.h,evidence="seen")
    def test_path(self):
        self.submit()
        self.reflect(True)
        self.assertFalse(self.reflect(True)["replies"][0]["matched"])
        with self.assertRaises(ValueError):self.review("/root")
        for who in (self.a,self.sub,self.lead,"/root"):
            self.assertEqual(handoff_api.inbox(self.state(),who)[0]["id"],"b")
            self.review(who)
        self.assertEqual(self.state()["tasks"]["c"]["state"],"reserved")
        self.ev("compose11",self.a,id="a",evidence=self.file("a",b"a"))
        self.assertEqual(self.state()["v11"]["cases"]["a"]["stage"],"verify")
    def test_repair(self):
        self.submit()
        self.reflect(False)
        self.assertEqual(handoff_api.inbox(self.state(),self.worker)[0]["stage"],"repair")
        self.ev("bind11",self.worker,id="b",evidence=self.file("b",b"new"))
        self.reflect(True)
        (self.work/"b.lean").write_bytes(b"stale")
        with self.assertRaises(ValueError):self.review(self.a)
    def test_stop(self):
        self.ev("stop")
        with self.assertRaises(ValueError):self.split("x")
    def test_cycle(self):
        self.split("a")
        with self.assertRaises(ValueError):self.split("b",parent="a",dep=["a"])
        self.assertEqual(self.state()["tasks"]["a"]["state"],"queued")
    def test_delegation(self):
        who=self.a+"/one"
        with self.assertRaises(ValueError):self.split("x",actor=who)
        self.ev("delegate11",self.a,child=who,group="h")
        self.split("x",actor=who)
        self.assertEqual(handoff_api.route(self.state(),"x"),[who,self.a,self.sub,self.lead,"/root"])
    def test_no_forgery(self):
        self.submit()
        self.ev("collect11",host="sim",batch="1",_rows=[{"bad":1}])
        self.assertEqual(self.state()["v11"]["cases"]["b"]["stage"],"verify")
    def test_wrong_owner(self):
        with self.assertRaises(ValueError):self.ev("enable11",mapping=dict(self.m,owner="bad"))
    def test_stale_receipt(self):
        self.submit()
        (self.work/"b.lean").write_bytes(b"new")
        self.reflect(True)
        self.assertEqual(self.state()["v11"]["cases"]["b"]["stage"],"verify")
        self.reflect(False)
        self.assertTrue(self.state()["v11"]["cases"]["b"]["source_revised"])
        self.ev("bind11",self.worker,id="b",evidence=self.file("b",b"new"))
        self.assertEqual(self.state()["v11"]["archive"][-1]["stage"],"repair")
    def test_native_event_auto_receipt(self):
        self.submit()
        (self.work/"v11-map.json").write_text(json.dumps(self.m))
        r=dict(sha256=self.h,module="b",source="work/b.lean",ok=True,receipt="test",batch="1")
        with patch("handoff_api.batches",return_value=[dict(batch="1")]),patch("batch_receipts.collect",return_value=[r]):
            out=self.ev("supply")
            self.assertEqual(out["receipt_updates"][0]["to"],self.a)
            self.assertNotIn("receipt_updates",self.ev("supply"))
if __name__=="__main__":unittest.main()
