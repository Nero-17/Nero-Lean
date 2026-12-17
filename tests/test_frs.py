import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nero-lean" / "scripts"))
from frs import assess


class TestFRS(unittest.TestCase):
    def test_bands(self):
        for v, word in [(0, "重设计"), (60, "重构"), (70, "上层"), (80, "局部"), (90, "立即")]:
            lo, hi, action, blockers = assess([str(v)] * 6, "YYYYYY")
            self.assertEqual((lo, hi, blockers), (v, v, []))
            self.assertIn(word, action)

    def test_weighted_and_interval(self):
        self.assertEqual(assess("85 95 80 90 85 60-80".split(), "YYYYYY")[:2], (83.5, 85.5))
        self.assertIn("上层", assess(["80"] * 5 + ["79-100"], "YYYYYY")[2])

    def test_veto(self):
        for flag in "NU":
            for i in range(6):
                gates = "Y" * i + flag + "Y" * (5-i)
                _, _, action, blockers = assess(["100"] * 6, gates)
                self.assertIn("上层", action)
                self.assertEqual(len(blockers), 1)

    def test_invalid(self):
        for val in ("101", "-1", "20-10", "1-2-3", "NaN"):
            with self.assertRaises(ValueError):
                assess([val] * 6, "YYYYYY")
        for flags in ("YYYYY", "YYYYY?", "YYYYYYY"):
            with self.assertRaises(ValueError):
                assess(["80"] * 6, flags)


if __name__ == "__main__":
    unittest.main()
