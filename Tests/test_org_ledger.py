"""Offline transition tests. No real native calls, remote jobs, or project data."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import native_ledger, handoff_api, org_ledger
from test_outline_map import paper, work

ROOT="/root"
G=ROOT+"/s0/u0/r0"
W=G+"/a"


def fixture(*args):
    return dict(paper(*args),verifier="/root/check",verifier_id="unique-verifier",reviewed=True,
                shared_pool=True,freeze_evidence="frozen")


class Test12(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work=Path(tmp.name)/"work"
        self.work.mkdir()
        self.cfg=self.work/"input.json"
        self.c=dict(project="P",version="V",tasks=[],gate=dict(
            frs=80,hard=True,frozen=True,downstream=True,evidence="downstream"))
        self.save()
        self.i=0
        self.ev("init")
    def save(self):
        self.cfg.write_text(json.dumps(self.c))
    def state(self):
        return handoff_api.snapshot(self.cfg)
    def event(self,op,actor=ROOT,**kw):
        self.i+=1
        e=dict(op=op,actor=actor,project="P",version="V",owner="O",
            batch=str(self.i),native_checked=True,stable=True,pilot_receipt="pilot",
            lifecycle_checked=True,evidence="event"+str(self.i),light=True)
        e.update(kw)
        return e
    def ev(self,*a,**kw):
        return native_ledger.run(self.cfg,[self.event(*a,**kw)])
    def boot(self,m=None):
        self.ev("enable12",mapping=m or fixture(1,1,1,1))
    def leads(self):
        for _ in range(3):
            by=self.ev("wave12")["replies"][0]["by_parent"]
            todo=[self.event("manager12",p,child=r["child"],token=r["token"],native_id=r["child"])
                  for p,rows in by.items() for r in rows if r["role"]=="manager"]
            self.assertTrue(todo)
            native_ledger.run(self.cfg,todo)
    def pool(self):
        return self.ev("pool12",members=[dict(worker=W,native_id="id1")])["offers"][0]
    def start(self,p):
        w=p["worker"]
        self.key=p["sequence"][0]["id"]
        self.a=dict(worker=w,lease=p["lease"],id=self.key)
        self.ev("sent11",w.rsplit("/",1)[0],native_id="id1",**self.a)
        self.ev("start",w,**self.a)
    def submit(self,data=b"fixture"):
        (self.work/(self.key+".lean")).write_bytes(data)
        self.h=hashlib.sha256(data).hexdigest()
        self.ref="work/"+self.key+".lean#"+self.h
        return self.ev("submit",self.a["worker"],take11=True,evidence=self.ref,**self.a)
    def check(self,ok):
        row=dict(sha256=self.h,module=self.key,source="work/"+self.key+".lean",ok=ok,
                 receipt="fixture",error="" if ok else "first-error",batch="9")
        with patch("batch_receipts.collect",return_value=[row]):
            return self.ev("collect11","/root/check",batch="9",host="H")
    def approve(self):
        for p in handoff_api.route(self.state(),self.key):
            reply=self.ev("return11",p,id=self.key,sha256=self.h)
        return reply
    def scale(self,cap):
        return self.ev("scale",limit=cap,
            before=dict(seconds=30,metric="unique",receipts=["a"+str(cap)]),
            after=dict(seconds=30,metric="unique",receipts=["b"+str(cap),"c"+str(cap)]))
    def test_manager_guard(self):
        self.boot()
        self.leads()
        for name in [ROOT,ROOT+"/s0",G,"/root/check",W+"/bad"]:
            with self.assertRaises(ValueError):
                self.ev("pool12",members=[dict(worker=name,native_id="i")])
            with self.assertRaises(ValueError):self.ev("claim",worker=name,group=G)
        with self.assertRaises(ValueError):self.ev("pool12",members=[dict(worker=W,native_id=G)])
        with self.assertRaises(ValueError):self.ev("pool12",members=[dict(worker=W,native_id="unique-verifier")])
        for op in ("pool11","refill","adopt","parallel_team","compose11","bind11","split11","delegate11","supply"):
            with self.assertRaises(ValueError):self.ev(op)
        p=self.pool()
        with self.assertRaises(ValueError):self.ev("start",W,worker=W,lease=p["lease"],id=p["sequence"][0]["id"])
        self.start(p)
        with self.assertRaises(ValueError):self.ev("submit",G,take11=True,**self.a)
        with self.assertRaises(ValueError):self.ev("submit",W,**self.a)
        self.assertEqual(self.state()["workers"][W]["state"],"running")
    def test_join(self):
        m=fixture(1,1,1,1)
        m["sections"][0]["subsections"][0]["results"][0]["work"].append(
            dict(work("join"),kind="join",deps=["t0_0_0_0"]))
        self.boot(m)
        self.leads()
        self.start(self.pool())
        self.submit()
        self.check(True)
        self.assertEqual(native_ledger.available(self.state()),[])
        with self.assertRaises(ValueError):self.ev("return11",ROOT,id=self.key,sha256=self.h)
        p=self.approve()["offers"][0]
        self.assertEqual(p["sequence"][0]["id"],"join")
        self.start(p)
        self.submit(b"join")
        self.check(True)
        d=self.approve()["board"]["v12"]
        self.assertTrue(d["all_returned"])
        self.assertEqual(d["open_joins"],[])
        self.assertIsNone(d["final_acceptance"])
    def test_cross_pool(self):
        self.boot(fixture(2,1,1,1))
        self.scale(2)
        self.leads()
        self.start(self.pool())
        row=self.submit()["replies"][0]
        self.assertEqual(row["handoff11"]["mode"],"pool")
        self.assertNotEqual(row["sequence"][0]["group"],G)
        self.assertEqual(row["state"],"running")
        self.assertTrue(self.submit()["replies"][0]["replayed"])
    def test_repair(self):
        self.boot()
        self.leads()
        self.start(self.pool())
        self.submit()
        retry=self.check(False)["offers"][0]
        self.assertEqual(retry["sequence"][0]["first_error"],"first-error")
        self.start(retry)
        self.submit(b"fixed")
        self.check(True)
        self.assertTrue(self.approve()["board"]["v12"]["all_returned"])
        self.assertEqual(len(self.state()["v11"]["archive"]),1)
    def test_stop(self):
        self.boot()
        self.leads()
        self.start(self.pool())
        self.ev("stop")
        self.assertTrue(native_ledger.pulse(self.cfg)["hold"])
        with self.assertRaises(ValueError):self.ev("wave12")
        self.assertEqual(self.submit()["replies"][0]["handoff11"]["mode"],"held")
    def test_foreign(self):
        with self.assertRaises(ValueError):self.boot(dict(fixture(1,1,1,1),owner="foreign"))
        self.c["gate"]["frs"]=79.999
        self.save()
        with self.assertRaises(ValueError):self.boot()
        self.assertNotIn("v12",self.state())
    def test_lifecycle(self):
        self.boot()
        x=self.ev("wave12")["replies"][0]["by_parent"][ROOT][0]
        self.assertFalse(self.ev("wave12")["replies"][0]["by_parent"])
        with self.assertRaises(ValueError):self.ev("manager12",child=x["child"],token="bad",native_id="i")
        self.ev("reconcile12",child=x["child"],token=x["token"],confirmed_absent=True)
        self.leads()
        p=self.ev("wave12")["replies"][0]["by_parent"][G][0]
        self.assertEqual(p["action"],"spawn_agent")
        self.assertFalse(self.ev("wave12")["replies"][0]["by_parent"])
        self.start(p)
        self.submit()
    def test_large(self):
        self.boot(fixture(8,3,10,2))
        for size in [2,4,8,16,32,64,128,256,480]:self.scale(size)
        self.leads()
        wave=self.ev("wave12")
        by=wave["replies"][0]["by_parent"]
        self.assertEqual(len(by),240)
        self.assertEqual(len({r["sequence"][0]["id"] for rows in by.values() for r in rows}),480)
        self.assertEqual(wave["board"]["live_receipts_60s"],[])
        self.assertEqual(wave["board"]["v12"]["registered_leaves"],0)
        self.assertEqual(self.ev("wave12")["board"]["counts"]["reserved"],480)

    def test_reinforce(self):
        self.boot()
        self.leads()
        self.start(self.pool())
        self.ev("pool12",members=[dict(worker=G+"/b",native_id="id2")])
        helper=dict(work("aid"),kind="support")
        with self.assertRaises(ValueError):
            self.ev("assist12",G,id=self.key,reviewed=True,tasks=[dict(helper,output="work/"+self.key+".lean")])
        self.ev("assist12",G,id=self.key,reviewed=True,tasks=[helper])
        p=self.scale(2)["offers"][0]
        self.assertEqual(p["worker"],G+"/b")
        self.assertEqual(p["sequence"][0]["assist_for"],self.key)
        self.assertEqual(self.state()["workers"][W]["lease"],self.a["lease"])
        self.assertEqual(self.state()["tasks"][self.key]["worker"],W)

    def test_critical_pick(self):
        m=fixture(1,1,1,3)
        cards=m["sections"][0]["subsections"][0]["results"][0]["work"]
        cards[2].update(seconds=100,deps=[cards[1]["id"]])
        self.boot(m)
        self.leads()
        self.assertEqual(self.pool()["sequence"][0]["id"],cards[1]["id"])

    def test_old_config_cannot_bypass(self):
        self.boot()
        self.c["tasks"].append(dict(work("new"),group=G))
        self.save()
        with self.assertRaises(ValueError):self.ev("wave12")
        self.assertNotIn("new",self.state()["tasks"])

    def test_main_cannot_repair(self):
        self.boot()
        self.leads()
        self.start(self.pool())
        self.submit()
        self.check(False)
        with self.assertRaises(ValueError):self.ev("bind11",ROOT,id=self.key,evidence=self.ref)
        with self.assertRaises(ValueError):self.ev("start",G,worker=W,id=self.key,lease=self.a["lease"])
