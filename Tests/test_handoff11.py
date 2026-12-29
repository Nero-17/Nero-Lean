import unittest,concurrent.futures,json,io,contextlib
from unittest.mock import patch
import native_ledger,handoff_api,test_handoff_api
class Handoff(unittest.TestCase):
    setUp=test_handoff_api.Hierarchy.setUp
    ev=test_handoff_api.Hierarchy.ev
    split=test_handoff_api.Hierarchy.split
    state=test_handoff_api.Hierarchy.state
    file=test_handoff_api.Hierarchy.file
    pool=test_handoff_api.Hierarchy.pool
    def begin(self,*pre):
        self.split("a",*pre)
        p=self.pool()["offers"][0]
        who=self.worker
        self.ev("start",worker=who,lease=p["lease"],id="a")
        self.e=dict(op="submit",take11=True,actor=who,worker=who,lease=p["lease"],id="a",
                    owner="o",project="test",version="v",evidence=self.file("a"))
    def send(self,**kw):
        return native_ledger.run(self.cfg,[dict(self.e,**kw)])["replies"][0]
    def test_pool(self):
        self.begin()
        self.split("b")
        r=self.send()
        self.assertEqual((r["state"],r["handoff11"]["mode"]),("running","pool"))
        self.assertNotEqual(r["lease"],self.e["lease"])
        self.assertFalse(native_ledger.pulse(self.cfg)["followups"])
        self.assertTrue(self.send()["replayed"])
        self.assertEqual(self.state()["v11"]["cases"]["a"]["stage"],"verify")
        self.assertEqual(self.state()["tasks"]["b"]["state"],"running")
        self.send(id="b",lease=r["lease"],evidence=self.file("b"))
        self.assertFalse(self.send()["sequence"])
    def test_reserved_cli(self):
        self.begin("b","c")
        buf=io.StringIO()
        with contextlib.redirect_stdout(buf):
            native_ledger.main([str(self.cfg),"--handoff11",self.worker,self.e["lease"],"a",self.e["evidence"]])
        r=json.loads(buf.getvalue())
        self.assertEqual(r["handoff11"]["mode"],"reserved")
        self.assertEqual([x["id"] for x in r["sequence"]],["b","c"])
        self.assertGreater(r["ledger_ms"],0)
    def test_empty(self):
        self.begin()
        self.split("b",dep=["a"])
        self.assertEqual(self.send()["handoff11"]["mode"],"empty")
        self.assertEqual(self.state()["tasks"]["b"]["state"],"queued")
    def test_hold(self):
        self.begin("b")
        self.ev("stop")
        self.assertTrue(self.send()["hold"])
        self.assertFalse(self.send()["sequence"])
        self.assertNotEqual(self.state()["tasks"]["b"]["state"],"running")
    def test_stop_race(self):
        self.begin("b")
        def stop(*a):
            n11_candidate(*a)
            (self.work/"STOP").touch()
        n11_candidate=handoff_api.candidate
        with patch("handoff_api.candidate",side_effect=stop),self.assertRaises(ValueError):self.send()
        self.assertEqual(self.state()["tasks"]["a"]["state"],"running")
    def test_rollback(self):
        self.begin("b")
        for k,x in [("evidence",self.file("c")),("evidence","work/a.lean#"+"0"*64),
                    ("actor","/root"),("lease","old"),("owner","bad"),("take11",False),
                    ("project","bad"),("version","bad")]:
            with self.assertRaises(ValueError):self.send(**{k:x})
        self.assertEqual(self.state()["tasks"]["a"]["state"],"running")
        self.assertFalse(self.state()["v11"]["cases"])
    def test_race(self):
        self.begin()
        self.split("b")
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            rs=list(pool.map(lambda _:self.send(),range(2)))
        self.assertEqual(sum(bool(r.get("replayed")) for r in rs),1)
        self.assertEqual(len(self.state()["v11"]["handoffs"]),1)
        with self.assertRaises(ValueError):self.send(evidence=self.file("c"))
    def test_group(self):
        self.begin("b")
        self.ev("withdraw",worker=self.worker)
        self.assertTrue(self.send()["hold"])
        self.assertEqual(self.state()["workers"][self.worker]["state"],"quarantine")
if __name__=="__main__":unittest.main()
