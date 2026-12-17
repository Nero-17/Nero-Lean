"""Offline checks. The CLI test mocks the Lean subprocess."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nero-lean" / "scripts"))
import join


SPEC = {
    "imports": ["Init"],
    "theorem": "Nat.add_zero",
    "type": "∀ n : Nat, n + 0 = n",
    "downstream": {"type": "(1 : Nat) + 0 = 1", "call": "$target 1"},
}


def mock_log(spec):
    source = join.render(spec)
    rows = [re.search(r'IO.println "([^"]+)"', source)[1]]
    for name in re.findall(r"^#print axioms (.+)$", source, flags=re.M):
        rows.append(f"'{name}' does not depend on any axioms")
    return "\n".join(rows)


def invoke(*cmd):
    with redirect_stdout(StringIO()) as out, patch.object(sys, "argv", ["join.py", *map(str, cmd)]):
        join.main()
    return out.getvalue().strip()


class TestJoin(unittest.TestCase):
    def test_wrapped_axioms(self):
        log = mock_log(SPEC).replace("does not depend on any axioms",
            "depends on axioms: [propext,\n Classical.choice,\n Quot.sound]")
        self.assertEqual(len(join.inspect_log(SPEC, 0, log)), 3)
        self.assertNotIn("pp.width", join.render(SPEC))
        with self.assertRaises(ValueError):
            join.inspect_log(SPEC, 0, log.replace("Quot.sound", "Extra"))

    def test_harness(self):
        source = join.render(SPEC)
        self.assertIn("import Init", source)
        self.assertIn("theorem contract : (∀ n : Nat, n + 0 = n) := @Nat.add_zero", source)
        self.assertIn("theorem downstream : ((1 : Nat) + 0 = 1) := Nat.add_zero 1", source)
        self.assertIn("isDefEq actualType expected.type", source)
        self.assertIn("body.getAppFn'.isConstOf `Nat.add_zero", source)
        self.assertEqual(source.count("#print axioms "), 3)
        s = deepcopy(SPEC)
        s["downstream"] = {"type": "1 = (1 : Nat) + 0", "consumer": "Eq.symm",
                           "call": "Eq.symm ($target 1)"}
        source = join.render(s)
        self.assertIn("body.getAppFn'.isConstOf `Eq.symm", source)
        self.assertIn("a.getAppFn'.isConstOf `Nat.add_zero", source)

    def test_parameterized(self):
        s = deepcopy(SPEC)
        s.update(opens=["Nat"], scoped=["Classical"])
        s["downstream"] = {"parameters": "(n : Nat)", "type": "(n+1)+0 = n+1",
                           "call": "$target (n+1)"}
        src = join.render(s)
        self.assertIn("open Nat\nopen scoped Classical", src)
        self.assertIn("theorem downstream (n : Nat) :", src)
        self.assertIn("joined.value.getLambdaBody", src)
        for params in ("n", "(n : Nat := 1)", "(n : _)"):
            s["downstream"]["parameters"] = params
            with self.subTest(params=params), self.assertRaises(ValueError):
                join.render(s)

    def test_strict_input(self):
        for replacement in ("$target", "True.intro", "($target 0)", "$target 0 -- comment",
                            "$target sorry", "$target 1\naxiom B : False", "$target _",
                            "$target 0 /- -/", "$target (by admit)", "$target $target"):
            spec = deepcopy(SPEC)
            spec["downstream"]["call"] = replacement
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                join.render(spec)
        for changes in ({"imports": []}, {"imports": ["Mathlib\n#eval bad"]},
                        {"type": "False → _"}, {"theorem": "Nat.foo;cmd"},
                        {"axioms": ["bad"]}, {"universes": ["u v"]}, {"downstream": {}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                join.render({**SPEC, **changes})

    def test_reject_missing_evidence_and_extra_axioms(self):
        ok = mock_log(SPEC)
        reports = join.inspect_log(SPEC, 0, ok)
        self.assertEqual(len(reports), 3)
        phrase = "does not depend on any axioms"
        axioms = "depends on axioms: [propext, Classical.choice, Quot.sound]"
        self.assertEqual(set(join.inspect_log(SPEC, 0, ok.replace(phrase, axioms))[
            "Nat.add_zero"]), join.ALLOWED)
        for bad in ("", ok.split("\n", 1)[1], ok.rsplit("\n", 1)[0], ok + "\n" + ok,
                    ok.replace(phrase, "depends on axioms: [sorryAx]"),
                    ok.replace(phrase, "depends on axioms: [propext, paper.Gap]", 1),
                    ok.replace(phrase, "depends on axioms: []"), ok+"\nwarning: uses 'sorry'"):
            with self.assertRaises(ValueError):
                join.inspect_log(SPEC, 0, bad)
        with self.assertRaises(ValueError):
            join.inspect_log(SPEC, 1, ok)

    @patch.object(join.subprocess, "run")
    def test_cli_evidence_and_drift(self, run):
        with tempfile.TemporaryDirectory() as d:
            spec, check, report = (Path(d) / x for x in ("s.json", "Probe.lean", "out.json"))
            spec.write_text(json.dumps(SPEC), encoding="utf-8")
            pin = invoke("generate", spec, check)
            args = (spec, check, pin, report)
            run.return_value = subprocess.CompletedProcess([], 0, mock_log(SPEC).encode())
            self.assertTrue(json.loads(invoke("run", *args))["join_passed"])
            self.assertTrue(json.loads(invoke("audit", *args))["join_passed"])
            with self.assertRaises(ValueError):
                invoke("run", *args)
            self.assertEqual(run.call_count, 1)
            spec.write_text(json.dumps({**SPEC, "type": "False → True"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "drift"):
                invoke("audit", *args)
            spec.write_text(json.dumps(SPEC), encoding="utf-8")
            record = json.loads(report.read_text(encoding="utf-8"))
            record["wall_seconds"] = 1000
            report.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "drift"):
                invoke("audit", *args)
            check.write_text("theorem fake : True := by trivial", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "drift"):
                invoke("audit", *args)

    @patch.object(join.subprocess, "run")
    def test_failed_trial_keeps_diagnostics(self, run):
        with tempfile.TemporaryDirectory() as d:
            spec, check, report = (Path(d) / x for x in ("s.json", "Probe.lean", "out.json"))
            spec.write_text(json.dumps(SPEC), encoding="utf-8")
            pin = invoke("generate", spec, check)
            run.return_value = subprocess.CompletedProcess([], 1, b"error: type mismatch")
            with self.assertRaises(ValueError):
                invoke("run", spec, check, pin, report)
            self.assertIn("type mismatch", json.loads(report.read_text(encoding="utf-8"))["log"])


if __name__ == "__main__":
    unittest.main()
