from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "nero-lean/scripts"))
from search import acceptable, search
from nero import load_graph


class SearchTests(unittest.TestCase):
    def test_log(self):
        line = "'neroRouteProbe' depends on axioms: [propext, Classical.choice]"
        self.assertTrue(acceptable(0, line))
        for code, log in [(1, line), (0, ""), (0, line + "\nsorry"),
                          (0, line.replace("propext", "extra")),
                          (0, line + "\n" + line)]:
            self.assertFalse(acceptable(code, log))

    @patch("search.subprocess.run")
    def test_until_hit(self, run):
        graph = load_graph(root / "examples/Shared.json")
        run.side_effect = [subprocess.TimeoutExpired([], 30),
                           subprocess.CompletedProcess([], 1, b"error: failed"),
                           subprocess.CompletedProcess([], 0,
                                b"'neroRouteProbe' does not depend on any axioms")]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out"
            r = search(graph, "first", dest)
            self.assertTrue(r["attempts"][0]["timed_out"])
            self.assertEqual(r["hits"], ["Probe03.lean"])
            self.assertEqual(r["gate"], "blocked")
            self.assertEqual((dest / "Probe02.log").read_bytes(), b"error: failed")
            with self.assertRaises(FileExistsError):
                search(graph, "first", dest)
            with self.assertRaises(ValueError):
                search(load_graph(root / "examples/Shared.json", ["shared"]), "shared", dest)
