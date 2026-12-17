import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "nero-lean" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import cost


class CostTests(unittest.TestCase):
    def setUp(self):
        self.arm = dict(target="T", environment="E", acceptance="A",
                        status="passed", failures=0, wall_s=10)
        self.other = dict(self.arm, wall_s=8)
        self.pair = dict(id="1", baseline=self.arm, candidate=self.other)
        self.data = dict(pairs=[self.pair])

    def pooled(self):
        return cost.compare(self.data)["pooled"]["metrics"]

    def test_elapsed_cpu_and_token_domains(self):
        self.arm.update(cpu_s=15, failures=3, model_tokens=110, cached_tokens=50,
                        tool_tokens=1200)
        self.other.update(cpu_s=20, failures=1, model_tokens=100, cached_tokens=80,
                          tool_tokens=200)
        result = cost.compare(self.data)["pooled"]
        self.assertEqual(result["failures"], {"baseline": 3, "candidate": 1})
        metrics = result["metrics"]
        self.assertEqual(metrics["wall_s"]["saved_pct"], 20)
        self.assertEqual(metrics["cpu_s"]["saved"], -5)
        self.assertEqual(metrics["model_tokens"]["saved"], 10)
        self.assertEqual(metrics["cached_tokens"]["saved"], -30)
        self.assertEqual(metrics["tool_tokens"]["saved"], 1000)
        self.assertIsNone(metrics["usd"]["saved"])

    def test_unknown_and_zero(self):
        self.arm.update(model_tokens=0, usd=0, wall_s=0)
        self.other.update(usd=1, model_tokens=None)
        metrics = self.pooled()
        self.assertIsNone(metrics["model_tokens"]["saved"])
        self.assertIsNone(metrics["usd"]["saved_pct"])
        self.assertEqual(metrics["usd"]["saved"], -1)
        self.assertIsNone(metrics["wall_s"]["saved_pct"])
        self.assertIsNone(metrics["wall_s"]["break_even_batches"])

    def test_fractional_costs_and_payback(self):
        self.arm.update(usd=0.3)
        self.other.update(usd=0.2)
        self.data["setup"] = dict(wall_s=5, usd=0.3)
        metrics = self.pooled()
        self.assertEqual(metrics["usd"]["break_even_batches"], 3)
        self.assertEqual(metrics["usd"]["net_saved"], -0.2)
        self.assertEqual(metrics["wall_s"]["break_even_batches"], 3)
        self.assertEqual(metrics["wall_s"]["net_saved_pct"], -30)
        self.data["setup"]["wall_s"] = 0
        self.assertEqual(self.pooled()["wall_s"]["break_even_batches"], 1)
        self.other["wall_s"] = 11
        self.assertIsNone(self.pooled()["wall_s"]["break_even_batches"])

    def test_weighted_pool_and_unknown_setup(self):
        self.arm["tool_tokens"] = self.other["tool_tokens"] = 1
        second = dict(id="2", baseline=dict(self.arm, wall_s=90),
                      candidate=dict(self.other, wall_s=42, tool_tokens=None))
        self.data["pairs"].append(second)
        metrics = self.pooled()
        self.assertEqual(metrics["wall_s"]["saved_pct"], 50)
        self.assertIsNone(metrics["wall_s"]["net_saved"])
        self.assertIsNone(metrics["tool_tokens"]["saved"])

    def test_incomplete_does_not_imply_savings(self):
        for status in ("partial", "failed", "blocked"):
            second = dict(id="2", baseline=self.arm,
                          candidate=dict(self.other, wall_s=None, status=status, failures=1))
            report = cost.compare({"pairs": [self.pair, second], "setup": {"wall_s": 3}})
            self.assertFalse(report["pooled"]["complete"])
            self.assertEqual(report["pairs"][0]["metrics"]["wall_s"]["saved"], 2)
            self.assertIsNone(report["pooled"]["metrics"]["wall_s"]["saved"])
            self.assertIsNone(report["pooled"]["metrics"]["wall_s"]["break_even_batches"])
            self.assertEqual(report["pooled"]["failures"]["candidate"], 1)
        self.arm.update(status="partial")
        self.assertIsNone(self.pooled()["wall_s"]["saved"])

    def test_reject_noncomparable(self):
        for field in cost.MATCH:
            for value in ("modified", None, ""):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    cost.compare(dict(pairs=[dict(self.pair, candidate=dict(self.other, **{field: value}))]))
        for key in (*cost.MATCH, "status", "failures", "wall_s"):
            data = copy.deepcopy(self.data)
            del data["pairs"][0]["baseline"][key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                cost.compare(data)

    def test_malformed_and_wrong_units(self):
        for patch in (dict(model_tokens=1.5), dict(cached_tokens=3, model_tokens=2),
                      dict(cpu_s=-1), dict(wall_ms=23), dict(usd=float("nan")),
                      dict(wall_s=float("inf")), dict(failures=False), dict(status="ok"),
                      dict(status="failed", failures=0), dict(units="minutes")):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                cost.compare(dict(pairs=[dict(self.pair, baseline=dict(self.arm, **patch))]))
        for obj in (None, {"pairs":[]}, {"pairs":[self.pair, self.pair]},
                    dict(self.data, setup={"cpu_ms": 2}), dict(self.data, setup={"usd": -1})):
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                cost.compare(obj)

    def test_cli(self):
        cmd = [sys.executable, "-B", str(SCRIPTS / "cost.py"), "-"]
        sample = cost.__doc__.split("):\n", 1)[1].split("\n\n", 1)[0]
        self.other.update(status="blocked")
        for raw, rc in [(sample, 0), (json.dumps(self.data), 1),
                        ('{"pairs":[],"pairs":[]}', 2), ("null", 2)]:
            proc = subprocess.run(cmd, input=raw.encode(), capture_output=True)
            self.assertEqual(proc.returncode, rc, proc.stderr)
            if rc < 2:
                self.assertEqual(json.loads(proc.stdout)["pooled"]["complete"], rc == 0)
            else:
                self.assertIn(b"error:", proc.stderr)


if __name__ == "__main__":
    unittest.main()
