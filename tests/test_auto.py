"""Synthetic offline tests. Never start Lean, Lake, an adapter or SSH."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"nero-lean/scripts"))
import auto
import pilot_index as idx
import pilot_tools as t
from pilot_worker import Worker, limit, templates, candidates, trace


class TestAuto(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base=Path(d.name)
        self.calls=[]
        self.s=dict(auto.read(ROOT/"examples/Cluster.json"), scores=["80"]*6, gates="YYYYYY",
                    frozen="Y", trial="Y", trial_log="receipt", paused=False, whole_scope=True,
                    approved_gce_sandbox=True, evidence="review", state=str(self.base/"state"),
                    source=str(ROOT/"examples/Chain.lean"), suggest=False)
        self.s["fingerprint"]=auto.pin(self.s,"source")

    def fake(self,cmd,cwd,env,timeout):
        self.calls.append(cmd)
        source=(cwd/cmd[-1]).read_text(encoding="utf8")
        if "FAIL" in source:
            return 1,"Test.lean:1:1: error: unsolved goals\n⊢ True\n"
        (cwd/cmd[-1]).with_suffix(".olean").write_text("compiled "+source,encoding="utf8")
        return 0,"'X.a' does not depend on any axioms\n"

    def worker(self,folder="run",**options):
        w=Worker({**self.s,**options},self.base/folder,self.base,"fake",{"LEAN_PATH":"fixture"},self.fake)
        self.addCleanup(w.pool.shutdown)
        return w

    def test_stream_pause(self):
        import io
        with patch.object(auto,"host"), patch.object(auto,"read",side_effect=[self.s,dict(self.s,paused=True)]), \
                patch.object(auto,"dispatch",return_value=True) as send, \
                patch.object(sys,"stdin",io.StringIO("run\nrun\nrun\n")):
            self.assertEqual(auto.stream("unused",self.base/"stream"),0)
            self.assertEqual(send.call_count,1)

    def test_suggestion_is_not_a_pass(self):
        w=self.worker(suggest=True)
        def runner(cmd,cwd,env,timeout):
            src=(cwd/cmd[-1]).read_text()
            if "first " in src:
                self.fake(cmd,cwd,env,timeout)
                return 0,"LP3_PICK_1\n"
            if "rfl" in src:
                return self.fake(cmd,cwd,env,timeout)
            return 1,"T.lean:1:2: error: simp made no progress\n"
        w.runner=runner
        with patch("pilot_worker.os.getloadavg",return_value=(0,),create=True):
            self.assertFalse(w.batch({"T":"  simp\n"},{"T":[]},w.out,"s",{"T"}))
        self.assertFalse(w.rows[0]["ok"])
        self.assertEqual(w.rows[0]["suggestion"],"rfl")
        self.assertEqual([x["tag"] for x in w.rows],["main","portfolio","single"])

    def test_cycle_or_missing(self):
        w=self.worker()
        for deps in (["A"],["Missing"]):
            with self.assertRaises(ValueError):
                w.batch({"A":"body"},{"A":deps},w.out,"s",{"A"})
        self.assertEqual(self.calls,[])

    def test_unapproved_cluster(self):
        spec=dict(self.s,dag="never")
        del spec["source"]
        self.assertEqual(auto.decide(spec)["action"],"dag")
        self.assertEqual(auto.decide(dict(spec,trial="N"))["action"],"downstream")

    def test_gate(self):
        for delta in [dict(paused=True),dict(whole_scope=False),dict(scores=["79-99"]*6),
                      dict(gates="YYUYYY"),dict(frozen="N")]:
            spec={**self.s,**delta}
            self.assertEqual(auto.decide(spec)["action"],"paper")
            with self.assertRaises(ValueError):
                auto.dispatch(spec,self.base/"no")
        self.assertEqual(auto.decide(dict(self.s,trial="U"))["action"],"downstream")
        with self.assertRaises(ValueError):
            auto.dispatch(dict(self.s,revision="changed"),self.base/"no")
        self.assertFalse((self.base/"no").exists())

    def test_full_dispatch(self):
        with patch.dict(sys.modules,{'fcntl':MagicMock()}), patch.object(auto,"host"), patch.object(auto,"environment",return_value=(
                str(ROOT/"examples/Chain.lean"),{"LEAN_PATH":"fixture"})),patch.object(
                auto,"Worker",side_effect=lambda *a:Worker(*a,runner=self.fake)):
            out=self.base/"job"
            self.assertTrue(auto.dispatch(self.s,out))
            self.assertTrue(auto.read(out/"report.json")["full_acceptance_required"])
            self.assertEqual(len(self.calls),1)

    def test_split_merge(self):
        w=self.worker(split=True)
        self.assertIsNone(auto.execute(w,"source","salt"))
        contract=auto.read(w.out/"contract.json")["contract"]
        u=self.worker("next",batch=str(w.out/"batch"),contract=contract)
        self.assertTrue(auto.execute(u,"batch","salt"))
        self.assertEqual(len(self.calls),4)
        self.assertEqual(self.calls[-1][-1],"Merged.lean")
        v=self.worker("again",batch=str(w.out/"batch"),contract=contract)
        self.assertTrue(auto.execute(v,"batch","salt"))
        self.assertEqual(len(self.calls),5)

    def test_incremental(self):
        graph={"A":[],"B":["A"],"C":["B"]}
        def run(i,a,salt="env"):
            w=self.worker(str(i))
            return w.batch(dict(A=a,B="b",C="c"),graph,w.out,salt,{"C"})
        self.assertTrue(run(0,"a"))
        self.assertTrue(run(1,"a"))
        self.assertEqual(len(self.calls),4)
        self.assertTrue(run(2,"changed"))
        self.assertEqual(len(self.calls),7)
        self.assertTrue(run(3,"changed","new"))
        self.assertEqual(len(self.calls),10)
        self.assertFalse(run(4,"FAIL"))
        self.assertEqual(len(self.calls),11)

    def test_corruption(self):
        for i in range(2):
            w=self.worker(str(i))
            self.assertTrue(w.batch({"A":"a","B":"b"},{"A":[],"B":["A"]},w.out,"s",{"B"}))
            for path in self.base.glob("*/meta.json"):
                if (path.parent/"A.olean").exists():
                    (path.parent/"A.olean").write_text("broken")
        self.assertEqual(len(self.calls),4)

    def test_drift(self):
        p=self.base/"version"
        p.write_text("v1")
        a=idx.signature([p],self.base/"cache")
        p.write_text("version-two")
        self.assertNotEqual(a,idx.signature([p],self.base/"cache"))
        with self.assertRaises(ValueError):
            auto.graph_of(dict(deps={"A":[],"B":[]}),{"A":"","B":"import A"})

    def test_routing(self):
        log="a.lean:1:2: error: unsolved goals\n⊢ a +\n  b\nb.lean:3:2: error: next"
        d=t.extract(log)
        self.assertEqual((t.route(log,d),d[3]),("close","a + b"))
        self.assertEqual(t.seen(self.base/"db","err","v"),(1,False))
        self.assertEqual(t.seen(self.base/"db","err","v"),(2,True))
        self.assertEqual(limit(15,500),240)
        self.assertEqual(limit(300,30),300)

    def test_index(self):
        db=self.base/"db"
        self.assertIn("stepThree",idx.lookup([ROOT/"examples"],"stepThree",db))
        self.assertLessEqual(len(idx.lookup([ROOT/"examples"],"step",db,12)),12)
        self.assertEqual(idx.impact({"B":["A"],"C":["B"]},"A","C"),["A","B","C"])

    def test_templates(self):
        t.write(self.base/"template.txt","{{a}}\n")
        t.write(self.base/"job.json",json.dumps(dict(namespace="X",targets=["a"])))
        w=self.worker()
        self.assertTrue(templates(w,[self.base],"@@a\nby trivial",["@@a\nby trivial"]))
        self.assertIn("--incr-save=state",self.calls[0])
        self.assertIn("--incr-load=state",self.calls[1])
        self.assertNotIn("--incr-load=state",self.calls[2])
        with self.assertRaises(ValueError):
            t.render(self.base,{"a":"by sorry"})
        with self.assertRaises(ValueError):
            t.split_answer("@@a\none\n@@a\ntwo")
        self.assertFalse(t.parse("'X.a' depends on axioms: [bad]","X",["a"]))

    def test_rescue(self):
        src="  obtain ⟨x, h⟩ := foo\n  refine ⟨x, ?_⟩\n"
        self.assertIn("LP_TACTIC",trace(src))
        self.assertEqual(set(dict(candidates(src,None,"","E1",1))),{"elim","forward"})
        self.assertIn("simp",t.repair({"a":"(by decide)"},"Expected type must not contain free variables")["a"])
