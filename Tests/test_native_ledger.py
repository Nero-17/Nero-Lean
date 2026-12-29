import concurrent.futures, json, tempfile, unittest
from pathlib import Path
import native_ledger

class Queue(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name)/"input.json"
        self.c=dict(project="test",version="v",gate=dict(frs=80.005,hard=True,frozen=True,downstream=True,evidence="real.log"),
                    tasks=[dict(id=str(i),group="g",task="prove "+str(i)) for i in range(8)])
        self.save()
        self.ev("init",owner="original")
    def save(self):
        self.p.write_text(json.dumps(self.c))
    def ev(self,op,**kw):
        return native_ledger.run(self.p,[dict(op=op,**kw)])
    def claim(self):
        q=self.ev("claim",worker="a",group="g")["replies"][0]
        self.k=dict(worker="a",lease=q["lease"])
        self.ev("start",id="0",**self.k)
        return q
    def test_roll(self):
        self.claim()
        for i in range(8):
            r=self.ev("submit",id=str(i),evidence="rev/"+str(i),**self.k)
            self.assertEqual([x["id"] for x in r["replies"][0]["sequence"]],list(map(str,range(i+1,min(i+4,8)))))
            with self.assertRaises(ValueError):
                self.ev("submit",id=str(i),evidence="rev2",**self.k)
        self.assertEqual(r["board"]["counts"]["delivered"],8)
        self.assertIsNone(r["board"]["proof_acceptance"])
    def test_pause_recovery(self):
        self.claim()
        self.ev("stop")
        self.assertTrue(native_ledger.run(self.p)["board"]["hold"])
        with self.assertRaises(ValueError):
            self.ev("claim",worker="b",group="g")
        self.assertTrue(self.ev("submit",id="0",evidence="ok",**self.k)["replies"][0]["hold"])
        (self.p.parent/"nero10-private"/"STOP").unlink()
        self.assertTrue(native_ledger.run(self.p)["board"]["hold"])
        self.ev("resume",owner="original",user_authorization="explicit test restart")
        self.ev("release",writer_stopped=True,evidence="reconciled",**self.k)
        self.assertEqual(self.ev("claim",worker="b",group="g")["replies"][0]["sequence"][0]["id"],"1")
    def test_stale(self):
        self.claim()
        r=native_ledger.run(self.p,now=9999999999)["board"]
        self.assertEqual(r["live_receipts_60s"],[])
        self.assertEqual(r["stale"],["a"])
        self.ev("isolate",reason="lost",**self.k)
        with self.assertRaises(ValueError):
            self.ev("release",writer_stopped=False,evidence="no",**self.k)
    def test_revoke(self):
        self.c["gate"]["frs"]=79.999999
        self.save()
        with self.assertRaises(ValueError):
            self.claim()
        self.assertTrue(native_ledger.run(self.p)["board"]["hold"])
    def test_change(self):
        self.c["version"]="drift"
        self.save()
        with self.assertRaises(ValueError):
            self.claim()
    def test_invalid(self):
        for edit in (dict(deps=["0"]),dict(deps=["absent"]),dict(task="replaced")):
            self.c["tasks"][0].update(edit)
            self.save()
            with self.assertRaises(ValueError):
                native_ledger.run(self.p)
    def test_blocked(self):
        self.claim()
        self.c["tasks"].append(dict(id="next",group="g",task="uses zero",deps=["0"]))
        self.save()
        r=self.ev("blocked",id="0",evidence="missing",**self.k)
        self.assertEqual(r["board"]["ready"]["g"],4)
        self.assertEqual(r["replies"][0]["sequence"][0]["id"],"1")
    def test_atomic(self):
        self.claim()
        with self.assertRaises(ValueError):
            native_ledger.run(self.p,[dict(op="submit",id="0",evidence="s",**self.k)]*2)
        self.assertEqual(self.ev("submit",id="0",evidence="s",**self.k)["board"]["counts"]["delivered"],1)
    def test_race(self):
        e=dict(limit=2,native_checked=True,stable=True,evidence="compare",before=dict(seconds=60,metric="accepted",receipts=["a"]),
               after=dict(seconds=60,metric="accepted",receipts=["b","c"]))
        with self.assertRaises(ValueError):
            self.ev("scale",**{**e,"stable":False})
        self.ev("scale",**e)
        def race(i):
            try:
                return [x["id"] for x in self.ev("claim",worker="w"+str(i),group="g")["replies"][0]["sequence"]]
            except ValueError as err:
                self.assertIn("stage full",str(err))
                return []
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            ids=sum(pool.map(race,range(12)),[])
        self.assertEqual(len(set(ids)),6)
        self.assertEqual(len(ids),6)
    def scale(self,cap):
        self.ev("scale",limit=cap,native_checked=True,stable=True,evidence="test",
                before=dict(seconds=60,metric="tests",receipts=["baseline"]),
                after=dict(seconds=60,metric="tests",receipts=["r"+str(cap),"s"+str(cap)]))
    def test_roster(self):
        self.scale(2)
        rows=[dict(worker=i,group="g") for i in "ab"]
        r=self.ev("refill",idle=rows,owner="original")["replies"][0]["offers"]
        self.assertEqual([[x["id"] for x in w["sequence"]] for w in r],[["0","2","4"],["1","3","5"]])
        self.assertFalse(self.ev("refill",idle=[],owner="original")["replies"][0]["offers"])
        with self.assertRaises(ValueError):
            self.ev("refill",idle=rows,owner="original")
    def test_unlock_idle(self):
        self.scale(2)
        self.c["tasks"].append(dict(id="lift",task="lift",group="lift",deps=["0"]))
        self.save()
        self.ev("refill",idle=[dict(worker="b",group="lift")],owner="original")
        self.claim()
        r=self.ev("submit",id="0",evidence="first",**self.k)
        self.assertEqual(r["offers"][0]["worker"],"b")
        self.assertEqual(r["offers"][0]["sequence"][0]["id"],"lift")
        self.assertEqual(r["board"]["live_receipts_60s"],["a"])
    def test_idle_supply_and_withdraw(self):
        self.ev("refill",idle=[dict(worker="b",group="new")],owner="original")
        self.ev("withdraw",owner="original",worker="b")
        self.c["tasks"].append(dict(id="new",task="late",group="new"))
        self.save()
        self.assertFalse(self.ev("supply",owner="original")["offers"])
        self.assertTrue(self.ev("refill",idle=[dict(worker="b",group="new")],owner="original")["replies"][0]["offers"])
    def test_batch(self):
        jobs=[dict(id="bad",status="failed"),dict(id="wait",status="pending",deps=["bad"]),
              dict(id="slow",status="pending",timeout=True),dict(id="live",status="running"),
              dict(id="pass",status="passed",verified=True,receipt="r",fingerprint="F",receipt_fingerprint="F"),
              dict(id="fast",status="pending",deps=["pass"])]
        batch=dict(project="test",version="v",jobs=jobs)
        r=self.ev("plan",batch=batch)["replies"][0]
        self.assertEqual(r,dict(fast=["fast"],slow=["slow"],held={"wait":["bad"]},
                                    repair=["bad"],running=["live"],unverified=[]))
        jobs[4]["receipt_fingerprint"]="other"
        self.assertIn("fast",self.ev("plan",batch=batch)["replies"][0]["held"])
        jobs[4]["deps"]=["fast"]
        with self.assertRaises(ValueError):
            self.ev("plan",batch=batch)
    def test_150_synthetic(self):
        self.c["tasks"].extend(dict(id=str(i),task="prove "+str(i),group="g") for i in range(8,600))
        self.save()
        for cap in [2,4,8,16,32,64,128,150]:
            self.scale(cap)
        rows=[dict(worker="w"+str(i),group="g") for i in range(150)]
        r=self.ev("refill",idle=rows,owner="original")["replies"][0]["offers"]
        self.assertEqual(len(r),150)
        self.assertEqual(len({t["id"] for w in r for t in w["sequence"]}),450)
        keys=[dict(worker=w["worker"],lease=w["lease"],id=w["sequence"][0]["id"]) for w in r]
        native_ledger.run(self.p,[dict(op="start",**k) for k in keys])
        result=native_ledger.run(self.p,[dict(op="submit",evidence="e"+k["id"],**k) for k in keys])
        self.assertEqual(len({t["id"] for w in result["replies"] for t in w["sequence"]}),450)
        self.assertEqual(result["board"]["counts"]["delivered"],150)
    def test_group_supply(self):
        self.ev("refill",idle=[dict(worker="b",group="new")],owner="original")
        self.c["producers"]={"new":"lead","other":"second"}
        self.save()
        opts=dict(producer="lead",reviewed=True,version="v",owner="original",project="test",
                  group="new",source="paper 9",tasks=[dict(id="fresh",group="new",task="new theorem")])
        for edit in [dict(group="other"),dict(producer="second"),dict(reviewed=False),dict(version="drift"),
                     dict(tasks=[dict(id="fresh",group="other",task="drift")])]:
            with self.assertRaises(ValueError):
                self.ev("supply",**{**opts,**edit})
        result=self.ev("supply",**opts)
        self.assertEqual(result["offers"][0]["worker"],"b")
        self.assertEqual(result["offers"][0]["sequence"][0]["id"],"fresh")
        with self.assertRaises(ValueError):
            self.ev("supply",**opts)
        self.assertEqual(native_ledger.run(self.p)["board"]["counts"]["reserved"],1)
    def test_group_supply_and_renew(self):
        self.claim()
        self.c["producers"]={"g":"lead"}
        self.save()
        r=native_ledger.run(self.p,[dict(op="supply",group="g",producer="lead",source="section 2",reviewed=True,
                               owner="original",project="test",version="v",
                               tasks=[dict(id="new",task="new theorem",priority=50,group="g",deps=["0"])]),
                           dict(op="submit",id="0",evidence="proof",**self.k)])
        self.assertEqual(r["replies"][1]["sequence"][-1]["id"],"new")
    def test_lend_and_return(self):
        self.claim()
        self.ev("submit",id="0",evidence="a0",**self.k)
        row=dict(worker="b",group="other",handover="old slot b",prior_receipt="old success",writer_stopped=True)
        self.ev("adopt",owner="original",version="v",native_checked=True,stable=True,
                pilot_receipt="checked",retired_old_slots=True,members=[row])
        self.assertEqual(native_ledger.pulse(self.p)["free_slots"],1)
        self.ev("refill",owner="original",idle=[dict(worker="c",group="g")])
        self.assertTrue(native_ledger.pulse(self.p)["stage_full"])
        self.c["tasks"].append(dict(id="b1",group="other",task="other lemma"))
        self.save()
        self.assertFalse(self.ev("supply",owner="original")["offers"])
        with self.assertRaisesRegex(ValueError,"stage full"):
            self.ev("claim",worker="b",group="other")
        c=self.ev("claim",worker="c",group="g")["replies"][0]
        self.ev("isolate",worker="c",lease=c["lease"],reason="check")
        self.assertEqual(native_ledger.pulse(self.p)["free_slots"],0)
        self.ev("release",worker="c",lease=c["lease"],writer_stopped=True,evidence="cleared")
        self.ev("claim",worker="b",group="other")
        self.assertEqual(native_ledger.pulse(self.p)["free_slots"],0)
    def test_readonly_under_writer(self):
        db=self.p.parent/"nero10-private"/"state.sqlite3"
        c=native_ledger.sqlite3.connect(db)
        try:
            c.execute("BEGIN IMMEDIATE")
            self.assertTrue(native_ledger.pulse(self.p)["ready_without_idle"])
        finally:
            c.close()
        self.ev("claim",worker="c",group="g")
        self.assertEqual(native_ledger.pulse(self.p)["followups"][0]["worker"],"c")
        (self.p.parent/"PAUSE").touch()
        b=native_ledger.pulse(self.p)
        self.assertTrue(b["hold"])
        self.assertEqual(b["followups"],[])
    def test_foreground(self):
        out=[]
        claim=json.dumps([dict(op="claim",worker="a",group="g")])
        native_ledger.foreground(self.p,[claim.encode(),b"pulse",b"quit",b"stop"],out.append)
        self.assertEqual(out[1]["replies"][0]["worker"],"a")
        self.assertEqual(out[2]["followups"][0]["worker"],"a")
        self.assertFalse(native_ledger.pulse(self.p)["hold"])
        native_ledger.foreground(self.p,["stop",claim],out.append)
        self.assertTrue(native_ledger.pulse(self.p)["hold"])
    def test_foreground_stale(self):
        out=[]
        native_ledger.foreground(self.p,["bad","stop"],out.append)
        self.assertTrue(out[-1]["reconcile_before_retry"])
        with self.assertRaisesRegex(ValueError,"project changed"):
            native_ledger.run(self.p,[dict(op="stop")],expected=dict(project="elsewhere"))
        self.assertFalse(native_ledger.pulse(self.p)["hold"])
    def test_multi_claim_fair(self):
        self.scale(2)
        self.scale(4)
        batch=[dict(op="claim",worker=k,group="g") for k in "abcd"]
        r=native_ledger.run(self.p,batch)
        self.assertEqual([len(x["sequence"]) for x in r["replies"]],[2,2,2,2])
        self.assertEqual(r["board"]["free_slots"],0)
    def test_start_auto_enroll(self):
        self.claim()
        for i in range(8):
            self.ev("submit",id=str(i),evidence=str(i),**self.k)
        self.assertEqual(native_ledger.pulse(self.p)["group_shortfall"],{"g":3})
        self.c["tasks"].append(dict(id="9",group="g",task="new assignment"))
        self.save()
        r=self.ev("supply",owner="original")
        self.assertEqual(r["offers"][0]["worker"],"a")
        self.assertEqual(r["board"]["live_receipts_60s"],[])
    def test_transfer(self):
        self.claim()
        row=dict(worker="b",group="g",handover="old slot b",prior_receipt="old success",writer_stopped=True)
        opt=dict(owner="original",version="v",native_checked=True,stable=True,
                 pilot_receipt="accepted",retired_old_slots=True,members=[row])
        with self.assertRaises(ValueError):
            self.ev("adopt",**opt)
        self.ev("submit",id="0",evidence="a0",**self.k)
        with self.assertRaises(ValueError):
            self.ev("adopt",**{**opt,"retired_old_slots":False})
        r=self.ev("adopt",**opt)
        self.assertEqual(r["offers"][0]["worker"],"b")
        self.assertEqual(r["board"]["limit"],2)
        with self.assertRaises(ValueError):
            self.ev("claim",worker="c",group="g")
        with self.assertRaises(ValueError):
            self.ev("adopt",**opt)
        self.scale(3)
        self.assertEqual(self.ev("claim",worker="c",group="g")["board"]["shared_limit"],2)
if __name__=="__main__":
    unittest.main()
