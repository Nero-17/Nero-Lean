import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nero-lean" / "scripts"))
from frs import assess


class TestFRS(unittest.TestCase):
    def test_bands(self):
        for value, word in [(0, "重设计"), (60, "重构"), (70, "难点"), (80, "全面形式化"), (100, "全面形式化")]:
            lo, hi, action, blockers = assess([str(value)] * 6, "YYYYYY", frozen="Y", trial="Y")
            self.assertEqual((lo, hi), (value, value))
            self.assertEqual(bool(blockers), value < 80)
            self.assertIn(word, action)

    def test_weighted_and_interval(self):
        self.assertEqual(assess("85 95 80 90 85 60-80".split(), "YYYYYY")[:2], (83.5, 85.5))
        lo, hi, action, blockers = assess(["80"] * 4 + ["79-100", "81"], "YYYYYY", frozen="Y", trial="Y")
        self.assertEqual((lo, hi), (79.95, 83.1))
        self.assertIn("第一阶段", action)
        self.assertEqual(len(blockers), 1)

    def test_veto(self):
        for flag in "NU":
            for i in range(8):
                gates = "Y" * i + flag + "Y" * (7-i)
                _, _, action, blockers = assess(["100"] * 6, gates[:6], frozen=gates[6], trial=gates[7])
                self.assertIn("第二阶段" if i==7 else "第一阶段", action)
                self.assertEqual(len(blockers), 1)

    def test_omitted_evidence(self):
        _, _, action, blockers = assess(["100"] * 6, "YYYYYY")
        self.assertIn("补齐准入条件", action)
        self.assertEqual(len(blockers), 1)
        self.assertTrue(all("(U)" in item for item in blockers))

    def test_bad_evidence(self):
        for bad in ("", "YY", "?", True, None):
            with self.assertRaises(ValueError):
                assess(["80"] * 6, "YYYYYY", frozen=bad)
            with self.assertRaises(ValueError):
                assess(["80"] * 6, "YYYYYY", trial=bad)

    def test_invalid(self):
        for val in ("101", "-1", "20-10", "1-2-3", "NaN"):
            with self.assertRaises(ValueError):
                assess([val] * 6, "YYYYYY")
        for flags in ("YYYYY", "YYYYY?", "YYYYYYY"):
            with self.assertRaises(ValueError):
                assess(["80"] * 6, flags)


if __name__ == "__main__":
    unittest.main()
