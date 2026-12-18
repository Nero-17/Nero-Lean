"""Offline unit tests. No Lean or external model access."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nero-lean/scripts'))
import auto
import flow
import model_cli
import pilot_tools as t
from pilot_worker import Worker


class Flow(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out=Path(tmp.name)
        self.s=dict(approved_adapter=True,models={"fast":["fake"],"strong":["other"]},
                    scope="test",revision="1",environment="fake",acceptance="closed",
                    templates=[],scores=["85"]*6,gates="YYYYYY",whole_scope=True,
                    frozen="Y",trial="Y",trial_log="receipt",paused=False)
        self.jobs=[]

    def add(self,k,context="shared",**opts):
        d=self.out/k
        d.mkdir()
        self.jobs.append(d)
        self.s['templates'].append(str(d))
        goal=k+" := {{"+k+"}}"
        t.write(d/'job.json',json.dumps(dict(targets=[k],namespace="X",hint="hint",
                                             goal=goal,**opts)))
        t.write(d/'short.txt',context)
        t.write(d/'template.txt',"PRIVATE\n"+goal)
        return d

    def test_repair(self):
        self.add("a",try_local=False)
        self.add("b",try_local=False)
        calls=[]
        def model(tier,prompt):
            self.assertNotIn("PRIVATE",prompt)
            calls.append(tier)
            if tier=="strong":
                self.assertNotIn("{{a}}",prompt)
                self.assertIn("wrong",prompt)
                return "@@b\nby fixed",dict(input_tokens=3,output_tokens=2)
            self.assertEqual(prompt.count("shared"),1)
            return "@@a\nby ok\n@@b\nby wrong",dict(input_tokens=10,output_tokens=3,cached_input_tokens=5)
        r=flow.run(self.s,self.jobs,self.out,model,lambda d,src,i:("wrong" not in src,"wrong"))
        self.assertEqual(calls,["fast","strong"])
        self.assertTrue(r["ok"])
        self.assertEqual(r["tokens"],18)

    def test_zero(self):
        self.add("a")
        r=flow.run(self.s,self.jobs,self.out,None,lambda *a:(True,""))
        self.assertEqual((r["tokens"],r["calls"],r["ok"]),(0,0,True))

    def test_batch_misses(self):
        self.add("a")
        self.add("b")
        r=flow.run(self.s,self.jobs,self.out,lambda *a:("@@a\nby ok\n@@b\nby ok",None),
                   lambda d,src,i:(i==0,""))
        self.assertEqual((r["calls"],r["ok"]),(1,True))

    def test_no_op(self):
        self.add("a",try_local=False)
        def check(d,source,i):
            return "dsimp" not in source,"Test.lean:3:2: error: `dsimp` made no progress"
        r=flow.run(self.s,self.jobs,self.out,lambda *a:("@@a\nby\n  dsimp only at h\n  exact h",None),check)
        self.assertTrue(r["ok"])
        self.assertEqual(r["calls"],1)
        self.assertNotIn("dsimp",t.read(self.out/"answer.txt"))

    def test_overlap(self):
        self.add("a",try_local=False)
        self.add("b",context="different",hard=True)
        checked=threading.Event()
        def model(tier,prompt):
            if tier=="strong":
                self.assertTrue(checked.wait(4))
                return "@@b\nby pass",None
            return "@@a\nby pass",None
        def verify(*args):
            checked.set()
            return True,""
        r=flow.run(self.s,self.jobs,self.out,model,verify)
        self.assertTrue(r["ok"])
        self.assertIsNone(r["tokens"])

    def test_no_bypass(self):
        d=self.add("a")
        self.assertEqual(auto.decide(dict(self.s,scores=["79"]*6))["action"],"paper")
        self.assertEqual(auto.decide(dict(self.s,trial="N"))["action"],"downstream")
        h=auto.pin(self.s,"templates")
        t.write(d/"short.txt","new")
        self.assertNotEqual(h,auto.pin(self.s,"templates"))
        self.assertNotEqual(auto.pin(self.s,"templates"),auto.pin(dict(self.s,models={"fast":["x"]}),"templates"))
        with self.assertRaises(ValueError):
            flow.Pool(dict(self.s,approved_adapter=False))("fast","")

    def test_bad(self):
        self.add("bad")
        r=flow.run(self.s,self.jobs,self.out,lambda *a:("@@bad\nby sorry",None),lambda *a:(False,"failed"))
        self.assertEqual(r["calls"],2)
        self.assertFalse(r["ok"])
        self.assertEqual(r["unsolved"],["bad"])

    def test_dispatch(self):
        self.add("a",try_local=False)
        def fake(cmd,cwd,env,timeout):
            (cwd/"Test.olean").touch()
            return 0,"'X.a' does not depend on any axioms\n"
        w=Worker(self.s,self.out,self.out,"fake",{"LEAN_PATH":"fake"},fake)
        self.addCleanup(w.pool.shutdown)
        with patch.object(flow.Pool,"__call__",return_value=("@@a\nby ok",dict(input_tokens=4,output_tokens=3))):
            self.assertTrue(auto.execute(w,"templates","x"))
            self.assertEqual(w.spec["measured_model_tokens"],7)

    def test_resident(self):
        script="import json,sys\nfor n,line in enumerate(sys.stdin): print(json.dumps(dict(answer=str(n))),flush=True)"
        pool=flow.Pool(dict(self.s,models={"fast":[sys.executable,"-u","-c",script]},session_turns=2))
        self.addCleanup(pool.close)
        self.assertEqual([pool("fast","hello")[0] for _ in range(3)],["0","1","0"])

    def test_cli_usage(self):
        event=dict(type="item.completed",item=dict(type="agent_message",text="@@x\nby ok"))
        end=dict(type="turn.completed",usage=dict(input_tokens=42,output_tokens=8))
        def capture():
            return (json.dumps(event)+"\n"+json.dumps(end)).encode()
        self.assertEqual(model_cli.decode(capture())["usage"],end["usage"])
        event["item"]["type"]="command_execution"
        with self.assertRaises(ValueError):
            model_cli.decode(capture())

    def test_single_backend(self):
        self.add("a",hard=True)
        self.add("b",try_local=False)
        r=flow.run(dict(self.s,models={"fast":["fake"]}),self.jobs,self.out,
                   lambda *a:("@@a\nby ok\n@@b\nby ok",None),lambda *a:(True,""))
        self.assertEqual((r["calls"],r["ok"]),(1,True))

    def test_session_isolation(self):
        script="import json,sys\nfor line in sys.stdin: print(json.dumps(dict(answer=str(json.loads(line)['reset']))),flush=True)"
        for reuse in (True,False):
            pool=flow.Pool(dict(self.s,models={"fast":[sys.executable,"-u","-c",script]},
                                reuse_context=reuse))
            self.addCleanup(pool.close)
            self.assertEqual(pool("fast","a")[0],"True")
            self.assertEqual(pool("fast","b")[0],str(not reuse))
