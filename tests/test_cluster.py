import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import contextlib
import io

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "nero-lean/scripts"))
import cluster as c


class ClusterTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.out = self.base / "run.jsonl"
        self.raw = (ROOT / "examples/Cluster.dlake").read_bytes()
        self.dag = json.loads(self.raw)
        self.review = c.read(ROOT / "examples/Cluster.json")
        self.ready = dict(self.review, whole_scope=True, paused=False,
                          approved_gce_sandbox=True, gates="YYYYYY", scores=["80"]*6,
                          frozen="Y", trial="Y", trial_log="fixture", evidence="fixture",
                          dag_sha256=c.sha(self.raw), binary_sha256="b"*64)

    def test_no_ssh_when_blocked(self):
        for change in [self.review, dict(scores=["79-100"]*6), dict(paused=True),
                       dict(approved_gce_sandbox=False), dict(frozen="U"),
                       dict(whole_scope=False), dict(gates="YYUYYY"), dict(trial="N"),
                       dict(trial_log=""), dict(expected_modules=["P.Left"]),
                       dict(fingerprint="b"*64), dict(dag_sha256="a"*64)]:
            with self.assertRaises(ValueError):
                c.run({**self.ready, **change}, self.raw, self.out, self.fail)
            self.assertFalse(self.out.exists())

    @unittest.skipUnless(sys.version_info >= (3, 11), "peer requires Python 3.11")
    def test_live_profile_pin(self):
        base = self.base.resolve()
        (base / "bin").mkdir()
        (base / "project").mkdir()
        (base / "bin/distrilake").write_bytes(b"fixture")
        (base / "project.dlake").write_bytes(self.raw)
        config = c.configs(self.ready["peers"], self.ready["path"], 1)[0]
        (base / "peer.toml").write_text(config + 'secret_key = "fixture"')
        argv = ["peer", str(base), c.sha(self.raw), config, "pin", "30", c.sha(b"fixture")]
        def profile(cmd, **kwargs):
            self.assertEqual(cmd[1], "profile")
            Path(cmd[cmd.index("--out")+1]).write_text(json.dumps(live))
            return subprocess.CompletedProcess(cmd, 0)
        with contextlib.chdir(base), contextlib.redirect_stdout(io.StringIO()), \
                patch.object(sys, "argv", argv), patch.object(subprocess, "Popen") as proc:
            def simulate(cmd, **kwargs):
                profile(cmd)
                from unittest.mock import Mock
                return Mock(wait=Mock(return_value=0))
            proc.side_effect = simulate
            live = self.dag
            with self.assertRaises(SystemExit) as ok:
                exec(c.REMOTE, {})
            self.assertEqual(ok.exception.code, 0)
            live = dict(self.dag, fingerprint="f"*64)
            with self.assertRaisesRegex(ValueError, "live checkout"):
                exec(c.REMOTE, {})

    def test_commands(self):
        calls = []
        def fake(cmd, **kwargs):
            argv = shlex.split(cmd[-1])
            compile(argv[2], "remote", "exec")
            self.assertIn("StrictHostKeyChecking=yes", " ".join(cmd))
            self.assertEqual(argv[4], c.sha(self.raw))
            self.assertIn("id = " + str(self.ready["peers"].index(cmd[-2])+1), argv[5])
            calls.append(argv[6])
            return subprocess.CompletedProcess(cmd, 0, "peer.log", "")
        c.run(self.ready, self.raw, self.out, fake)
        self.assertEqual(calls, ["pin"]*2+["check"]*2+["build"]*2+["lake"]*2)
        self.assertTrue(json.loads(self.out.read_text().splitlines()[-1])["full_acceptance_required"])
        with self.assertRaises(FileExistsError):
            c.run(self.ready, self.raw, self.out, fake)

    def test_fail_fast(self):
        for fail in ["pin","check","build","lake"]:
            def fake(cmd, **kwargs):
                rc = int(shlex.split(cmd[-1])[6] == fail and cmd[-2].endswith(".2"))
                return subprocess.CompletedProcess(cmd, rc, "", "")
            out = self.base / fail
            with self.assertRaisesRegex(ValueError, fail):
                c.run(self.ready, self.raw, out, fake)
            self.assertEqual(json.loads(out.read_text().splitlines()[-1])["phase"], fail)

    def test_config_safety(self):
        for hosts in [["10.1.1.1"]*2, ["10.1.1.1","8.8.8.8"], ["localhost"]]:
            with self.assertRaises(ValueError):
                c.configs(hosts, self.ready["path"], 1)
        for path in ["/mnt/live","/mnt/nero-bench/../live","/mnt/nero-bench/"]:
            with self.assertRaises(ValueError):
                c.configs(self.ready["peers"], path, 1)

    def test_graph(self):
        p = c.plan(self.dag, 2)
        self.assertEqual((p["total_cost"], p["critical_cost"], p["repeated_cost"]), (10,7,2))
        self.assertEqual(p["shard_costs"], [7,5])
        self.assertEqual(c.plan(self.dag, 1)["repeated_cost"], 0)
        self.dag["modules"]["P.Base"] = ["P.Left"]
        with self.assertRaises(ValueError):
            c.plan(self.dag, 2)
        self.dag["modules"]["P.Base"] = ["Missing"]
        with self.assertRaises(ValueError):
            c.plan(self.dag, 2)

    def test_one_sink(self):
        self.dag["modules"]["P.Left"].append("P.Right")
        self.assertEqual(len(c.plan(self.dag, 4)["shards"]), 1)

    def test_replay_scope(self):
        rows = []
        for i, mods in enumerate(c.plan(self.dag, 2)["shards"]):
            data = str(i).encode()
            (self.base / f"shard-{i}.log").write_bytes(data)
            rows.append(dict(shard=i, snapshot="c"*64, fingerprint=self.dag["fingerprint"],
                             modules=mods, kernel_ok=True, axioms_ok=True, skipped=[],
                             log_sha256=c.sha(data)))
        def check(rs):
            return c.audit(self.dag, 2, "c"*64, rs, self.base)
        self.assertEqual(check(rows)["reported_modules"], 3)
        for bad in [rows[:1], rows[::-1], [rows[0]]*2]:
            with self.assertRaises(ValueError):
                check(bad)
        for delta in [dict(skipped=["x"]), dict(snapshot="a"*64), dict(kernel_ok=False),
                      dict(axioms_ok=False), dict(modules=["P.Left"]), dict(log_sha256="a"*64)]:
            with self.assertRaises(ValueError):
                check([{**rows[0], **delta},rows[1]])
