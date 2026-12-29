import unittest,concurrent.futures
import native_ledger,handoff_api,parallel_team,test_handoff_api

class Parents(unittest.TestCase):
    setUp=test_handoff_api.Hierarchy.setUp
    ev=test_handoff_api.Hierarchy.ev
    split=test_handoff_api.Hierarchy.split
    state=test_handoff_api.Hierarchy.state
    file=test_handoff_api.Hierarchy.file
    def setup_wave(self,n=3):
        self.split(*list("abcdef")[:n])
        for old in (1,2):
            self.ev("scale",before=dict(seconds=60,metric="t",receipts=["b"]),
               after=dict(seconds=60,metric="t",receipts=["a"+str(old),"c"]),
               native_checked=True,stable=True,evidence="tested",limit=old*2)
    def wave(self,batch="w",parents=None,**kw):
        e=dict(project="test",batch=batch,native_checked=True,light=True,stable=True,pilot_receipt="verified",
            new=[dict(parent=p,group="h",name="w"+str(i)) for i,p in enumerate(parents or [self.lead,self.sub])])
        e.update(kw)
        return self.ev("parallel_team",**e)["replies"][0]
    def test_two_parents(self):
        self.setup_wave()
        a=self.wave()
        self.assertEqual(len(a["by_parent"]),2)
        q=a["by_parent"][self.lead][0]
        self.assertEqual(q["action"],"spawn_agent")
        p=dict(worker=q["worker"],lease=q["lease"],id=q["sequence"][0]["id"])
        with self.assertRaises(ValueError):self.ev("start",**p)
        with self.assertRaises(ValueError):self.ev("sent11",self.sub,**p,project="test",evidence="wrong",native_checked=True)
        self.ev("sent11",self.lead,**p,project="test",evidence="host",native_checked=True)
        self.assertEqual(parallel_team.view(self.cfg,self.lead)["by_parent"][self.lead][0]["action"],"confirm_start")
        self.ev("start",**p)
        self.ev("submit",**p,evidence=self.file("a"))
        self.assertEqual(self.state()["workers"][q["worker"]]["state"],"running")
        self.assertEqual(native_ledger.pulse(self.cfg)["parallel_team"]["started"],{"spawn":1})
    def test_reuse_wins(self):
        self.ev("pool11",native_checked=True,members=[dict(worker=self.worker,groups=["g","h"])])
        self.ev("supply")
        self.cfg.write_text(self.cfg.read_text().replace('"tasks": []','"tasks": [{"id":"a","group":"h","task":"a"}]'))
        a=self.wave()
        self.assertEqual(a["offered_reuse"],[self.worker])
        self.assertFalse(a["reserved_spawn"])
        self.assertEqual(a["by_parent"]["/root"][0]["action"],"followup_task")
        with self.assertRaises(ValueError):self.wave()
    def test_reject(self):
        self.setup_wave()
        for kw in (dict(stable=False),dict(light=False),dict(project="other"),dict(parents=["/root/bad"])):
            with self.assertRaises(ValueError):self.wave(**kw)
        self.assertFalse(self.state()["workers"])
    def test_pause(self):
        self.setup_wave()
        self.wave()
        self.ev("stop")
        self.assertFalse(parallel_team.view(self.cfg,"all")["by_parent"])
        with self.assertRaises(ValueError):self.wave("later")
    def test_race(self):
        self.setup_wave(1)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda p:self.wave(batch=p,parents=[p]),[self.lead,self.sub]))
        self.assertEqual(sum(len(r["reserved_spawn"]) for r in results),1)
    def test_empty(self):
        self.assertFalse(self.wave()["reserved_spawn"])
    def test_in_turn_not_woken_twice(self):
        self.split("a")
        q=self.ev("pool11",native_checked=True,members=[dict(worker=self.worker,groups=["h"])])["offers"][0]
        p=dict(worker=self.worker,lease=q["lease"],id="a")
        self.ev("start",**p)
        self.split("b")
        r=self.ev("submit",**p,evidence=self.file("a"))
        self.assertFalse(r["board"]["followups"])
        item=parallel_team.view(self.cfg,"/root")["by_parent"]["/root"][0]
        self.assertEqual(item["action"],"start_next_in_turn")
        self.assertNotEqual(item["lease"],q["lease"])
        self.ev("start",worker=self.worker,lease=item["lease"],id="b")
        self.assertEqual(native_ledger.pulse(self.cfg)["parallel_team"]["started"],{"reuse":1,"same_turn":1})
    def test_reconcile(self):
        self.setup_wave()
        self.wave()
        s=self.state()
        self.assertEqual(parallel_team.assignments(s,10**11,self.lead)[self.lead][0]["action"],"reconcile")
        self.assertFalse(native_ledger.pulse(self.cfg)["followups"])
if __name__=="__main__":unittest.main()
