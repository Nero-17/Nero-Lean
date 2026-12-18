"""Offline V5 regression tests. No Lean processes."""
from pathlib import Path
import tempfile
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"nero-lean/scripts"))
import resident
import strategy
import auto


class TestFive(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_frozen_edit(self):
        src="theorem t : P := by exact proofP\n"
        [(name,(a,b),opts)]=resident.variants(src,{})
        self.assertEqual(src[:a]+opts[1]+src[b:],"theorem t : P := proofP\n")
        for bad in ["by sorry","admit","x\naxiom y : P","#eval x","by native_decide"]:
            with self.assertRaises(ValueError):
                resident.variants(src,{"t":[bad]})
        with self.assertRaises(ValueError):
            resident.variants(src,{"wrong":["p"]})

    def test_beam(self):
        path=self.root/"X.lean"
        data=dict(ok=True,result=dict(path=str(path),version=3,readiness=dict(save_ready=True),
            document_progress=dict(done=True),diagnostics=dict(counts=dict(error=0,warning=0))))
        self.assertTrue(resident.ready(data,path,2))
        self.assertFalse(resident.ready(data,path,3))
        self.assertFalse(resident.ready(data,self.root/"Y.lean",1))
        data["result"]["document_progress"]["done"]=False
        self.assertFalse(resident.ready(data,path,1))

    def test_private(self):
        spec=dict(public_only=True,closure_reviewed=True,dependencies=["lib"])
        self.assertTrue(strategy.isolated(spec,{"A":"module\nimport B"}))
        for text in ["module\nimport all B","import B","module\nmeta import B"]:
            self.assertFalse(strategy.isolated(spec,{"A":text}))
        paths=[self.root/x for x in ("A.olean","A.olean.private","A.ir")]
        for p in paths:
            p.write_bytes(b"a")
        def key(public=True,up=()):
            return strategy.dependency_key(paths,"source",public,up)
        first,full=key(),key(False)
        paths[1].write_bytes(b"b")
        self.assertEqual(first,key())
        self.assertNotEqual(full,key(False))
        self.assertNotEqual(first,key(up=["changed"]))
        paths[0].write_bytes(b"b")
        self.assertNotEqual(first,key())

    def test_hints(self):
        s=dict(knowledge_db=str(self.root/"kb"),scope="a",revision="rev",environment="E")
        strategy.remember(s,[("A","theorem sample : P := secret\n")])
        self.assertFalse(strategy.hints(s,"sample"))
        s["scope"]="b"
        hit=strategy.hints(s,"sample")[0]
        self.assertNotIn("secret",str(hit))
        self.assertEqual(hit["scope"],"a")
        self.assertFalse(strategy.hints(dict(s,environment="F"),"sample"))

    def test_schedule(self):
        p=strategy.priorities({"A":[],"B":[],"C":["A"]},{"C":9,"B":7})
        self.assertGreater(p["A"],p["B"])
        self.assertEqual(strategy.category({"rc":137},""),"memory")
        self.assertEqual(strategy.category({},"no space left"),"storage")
        self.assertEqual(strategy.category({},"sorryAx"),"integrity")

    def test_review(self):
        p=self.root/"spec"
        p.write_text("test")
        s=dict(source=str(p),environment="E",revision="R",scope="P",acceptance="A")
        for k in ["public_only","proof_trials","knowledge_db","sessions"]:
            self.assertNotEqual(auto.pin(s,"source"),auto.pin({**s,k:True},"source"))
