from pathlib import Path
import sys
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "nero-lean/scripts"))
from audit import audit, packet
from nero import prefix, load_graph, prepare


def node(k, *previous, **fields):
    return {"id": k, "deps": list(previous), "statement": "P", "status": "verified", **fields}


def graph(*ns):
    return {"nodes": list(ns), "targets": [ns[-1]["id"]]}


class Tests(unittest.TestCase):
    def test_quantifier(self):
        q = prefix("∃ root : Nat, ∀ place : Nat, F root place")
        swapped = prefix("∀ place : Nat, ∃ root : Nat, F root place")
        a = audit(graph(node("n", expected_quantifiers=q, quantifiers=swapped)))
        self.assertEqual(a["findings"][0]["code"], "quantifier_scope")
        for s in ("∃! root, True", "∀ x, ∃ x, True", "∀ i, A → ∃ j, P i j"):
            with self.assertRaises(ValueError):
                prefix(s)

    def test_conflict_and_unused(self):
        d = graph(node("a", witnesses={"t": "x"}), node("b", witnesses={"t": "y"}),
                  node("noise"), node("t", "a", "b"))
        r = audit(d)
        self.assertEqual(r["findings"][0]["code"], "witness_conflict")
        self.assertEqual(r["unused"], ["noise"])
        d["nodes"][1]["witnesses"]["t"] = "x"
        self.assertEqual(audit(d)["gate"]["t"], "ready_for_lean_check")

    def test_missing_provider(self):
        for req in ("termination", "joint"):
            d = graph(node("old", provides=[req]), node("x", provides=["separate"]),
                      node("d", "x", requires=[req], provides=[req]))
            self.assertEqual(audit(d)["findings"][0]["code"], "missing_provider")
            d["nodes"][1].update(provides=[req], status="conditional")
            self.assertEqual(audit(d)["findings"][0]["code"], "unproved_requirement")

    def test_extra_assumptions(self):
        d = graph(node("x", assumptions=["new"]), node("y", "x"))
        self.assertEqual(audit(d)["gate"]["y"], "blocked")
        d["allowed_assumptions"] = ["new"]
        self.assertEqual(audit(d)["gate"]["y"], "ready_for_lean_check")

    def test_dag(self):
        for g in (graph(node("a", "b"), node("b", "a")), graph(node("a", "z")),
                  graph(node("a"), node("a"))):
            with self.assertRaises(ValueError):
                audit(g)
        g = graph(node("a", status="open"), node("b", "a"), node("c", "b", "a"))
        g["targets"] = ["b", "c"]
        self.assertEqual(audit(g)["ranked"][0]["count"], 2)
        self.assertEqual(audit(g)["gate"]["c"], "blocked")

    def test_big_chain(self):
        g = graph(node("0", status="open"), *(node(str(i), str(i-1)) for i in range(1, 10000)))
        self.assertEqual(audit(g)["gate"]["9999"], "blocked")

    def test_shared_example(self):
        g = load_graph(root / "examples/Shared.json")
        r = prepare(g, "second")
        self.assertEqual(r["audit"]["ranked"][0]["count"], 2)
        self.assertTrue({"witness_conflict", "quantifier_scope", "type_drift"} <=
                        {x["code"] for x in r["audit"]["findings"]})
        self.assertIn("acceptance", r["task"])
        self.assertIn("allowed_assumptions", r["routes"]["packets"]["fresh"])

    def test_flat(self):
        g = load_graph(root / "examples/Chain.lean")
        r = prepare(g, "stepThree")
        self.assertEqual([p["id"] for p in r["task"]["premises"]], ["stepTwo"])
        self.assertNotIn("stepOne", r["routes"]["packets"]["fresh"])


if __name__ == "__main__":
    unittest.main()
