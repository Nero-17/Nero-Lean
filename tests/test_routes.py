import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "nero-lean" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from routes import explore, write


def graph(**fields):
    return {
        "targets": ["finish"],
        "nodes": [
            {"id": "private", "statement": "earlier private proof", "tags": ["analytic"]},
            {"id": "secret", "statement": "enumerate evidence", "status": "open"},
            {"id": "finish", "statement": "requested conclusion", "deps": ["secret"], **fields},
        ],
    }


class TestRoutes(unittest.TestCase):
    def test_blind_and_scoped(self):
        report = explore(graph(baseline="private source", public_inputs=["public definition"],
                               allowed=["Result"], acceptance="test target", tags=["abstraction"]))
        packets = report["packets"]
        self.assertIn("private source", packets["baseline"])
        self.assertIn("secret", packets["rewrite"])
        for text in packets.values():
            self.assertNotIn("earlier private proof", text)
            self.assertIn("public definition", text)
            self.assertIn("Result", text)
            self.assertIn("test target", text)
        for needle in ("private", "secret", "abstraction", "finish", "enumerate"):
            self.assertNotIn(needle, packets["fresh"])
        self.assertEqual(report["methods"][0]["id"], "abstraction")
        self.assertNotIn("analytic", [m["id"] for m in report["methods"]])
        self.assertEqual(report["candidates"], [])

    def test_different_obstacles(self):
        for stimulus, required in [
            ("termination by recursive descent", ["certificate", "descent"]),
            ("∀ embedding use common sampling data", ["shared"]),
            ("多端联合投影与张量独立性", ["coordinates", "elimination"]),
        ]:
            g = graph()
            g["nodes"][1]["statement"] = stimulus
            selected = explore(g)["methods"]
            self.assertEqual([m["id"] for m in selected[:len(required)]], required)

    def test_neutral_statement(self):
        g = graph(public_statement="Find a lift for the joint range.")
        report = explore(g)
        self.assertNotIn("requested conclusion", report["packets"]["fresh"])
        self.assertIn("requested conclusion", report["packets"]["baseline"])
        self.assertIn("joint range", report["packets"]["fresh"])
        self.assertIn("coordinates", [m["id"] for m in report["methods"]])

    def test_type_frozen_for_probes(self):
        typ = "∀ n : Nat, n + 0 = n"
        probes = explore(graph(lean_type=typ, lemmas=["Nat.add_zero"]))["candidates"]
        self.assertIn("exact Nat.add_zero", [p["tactic"] for p in probes])
        self.assertIn("intros; omega", [p["tactic"] for p in probes])
        self.assertEqual(len(probes), len(set(p["source"] for p in probes)))
        for p in probes:
            self.assertTrue(p["source"].startswith(f"import Mathlib\n\ntheorem neroRouteProbe : {typ} := by\n"))
            self.assertIn("#print axioms neroRouteProbe", p["source"])
            self.assertNotIn("sorry", p["source"])

    def test_errors(self):
        for g in [graph(lean_type="True := by sorry"), graph(lean_type="True\n#eval IO.println 1"),
                  graph(lean_type="True", imports=["Foo\naxiom Bar : True"]),
                  graph(lean_type="True", lemmas=["foo; sorry"]), graph(tags="descent")]:
            with self.assertRaises(ValueError):
                explore(g)
        for bad in ("finish", "missing"):
            g = graph()
            g["nodes"][1]["deps"] = [bad]
            with self.assertRaises(ValueError):
                explore(g)
        g = graph()
        g["nodes"].append(g["nodes"][0])
        with self.assertRaises(ValueError):
            explore(g)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "case.json"
            dst = Path(d) / "out"
            src.write_text(json.dumps(graph(lean_type="True")), encoding="utf-8-sig")
            data = json.loads(subprocess.check_output(
                [sys.executable, "-B", str(SCRIPTS / "routes.py"), str(src), "--out", str(dst)]))
            self.assertEqual(data["packets"]["fresh"], (dst / "fresh.txt").read_text(encoding="utf-8").strip())
            self.assertEqual(len(data["candidates"]), len(list(dst.glob("*.lean"))))
            with self.assertRaises(FileExistsError):
                write(data, dst)


if __name__ == "__main__":
    unittest.main()
