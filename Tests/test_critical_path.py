import copy
import json
import unittest

from critical_path import rank, bottlenecks


def ledger(edges):
    return dict(tasks={k: dict(state="queued", spec=dict(deps=deps))
                       for k, deps in edges.items()},
                v12=dict(cards={k: dict(seconds=1, group="g") for k in edges}))


class CriticalTest(unittest.TestCase):
    def test_diamond(self):
        s = ledger(dict(a=[], b=["a", "a"], c=["a"], d=["b", "c"]))
        s["v12"]["cards"]["c"]["seconds"] = 5
        s["tasks"]["b"]["state"] = "delivered"
        original = copy.deepcopy(s)
        rows = {r["id"]: r for r in json.loads(json.dumps(bottlenecks(s)))}
        self.assertEqual(rows["a"]["path_seconds"], 7)
        self.assertEqual(rows["a"]["unlocks"], 2)
        self.assertEqual(rows["b"]["unlocks"], 0)
        self.assertGreater(rank(s)["c"], rank(s)["b"])
        self.assertEqual(s, original)
        s["v11"] = dict(cases=dict(c=dict(stage="returned")))
        self.assertNotIn("c", rank(s))
        self.assertEqual(bottlenecks(s)[0]["path_seconds"], 3)
        del s["v12"]["cards"]["b"]
        self.assertEqual(set(rank(s)), {"a", "d"})

    def test_ties(self):
        s = ledger(dict(a=[], b=[], c=[], d=[], e=["a"], f=["a"], g=["b"]))
        s["v11"] = dict(cases=dict(c=dict(stage="repair")))
        self.assertGreater(rank(s)["a"], rank(s)["b"])
        self.assertGreater(rank(s)["c"], rank(s)["d"])
        s["v12"]["failures"] = {"b": 2}
        self.assertGreater(rank(s)["b"], rank(s)["a"])
        self.assertTrue(all(i > 0 for i in rank(s).values()))

    def test_chain(self):
        s = ledger({str(i): [str(i-1)] if i else [] for i in range(1500)})
        rows = bottlenecks(s)
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["path_seconds"], 1500)
        self.assertEqual(bottlenecks(ledger({})), [])
        with self.assertRaises(ValueError):
            rank(ledger(dict(a=["b"], b=["a"])))


if __name__ == "__main__":
    unittest.main()
