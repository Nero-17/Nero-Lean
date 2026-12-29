"""NeroLean 3. Offline planner and gated SSH driver for trusted isolated GCE peers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from graphlib import TopologicalSorter
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import shlex
import subprocess
import time

from frs import assess


def require(ok, why):
    if not ok:
        raise ValueError(why)


def unique(items):
    data = dict(items)
    require(len(data) == len(items), "duplicate JSON key")
    return data


def read(path):
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def gate(review, fingerprint, scale=True):
    require(review["fingerprint"] == fingerprint and re.fullmatch("[0-9a-f]{64}", fingerprint),
            "stale review")
    for k in ("revision", "evidence", "scope", "environment", "cache", "acceptance"):
        require(isinstance(review[k], str) and review[k].strip(), "missing " + k)
    lo, _, _, blockers = assess(review["scores"], review["gates"],
                               frozen=review["frozen"], trial=review.get("trial", "U"))
    require(lo >= 80 and review["gates"] == "YYYYYY" and review["frozen"] == "Y"
            and review.get("whole_scope") is True and review.get("paused") is False
            and review.get("approved_gce_sandbox") is True, "phase one or unapproved")
    if scale:
        require(not blockers and review.get("trial_log", "").strip(), "need downstream evidence")


def plan(dag, count):
    """Balance sink closures by current load. No Lean calls."""
    graph = dag["modules"]
    require(dag["version"] == 2 and isinstance(graph, dict) and graph, "need v2 project DAG")
    require(type(count) is int and 1 <= count <= 256, "invalid shard count")
    for m, ds in graph.items():
        require(m and isinstance(ds, list) and all(d in graph for d in ds), "unknown dependency")
    order = list(TopologicalSorter(graph).static_order())
    require(type(dag["has_costs"]) is bool and set(dag["costs"]) == set(graph), "cost scope")
    require(all(type(w) is int and w > 0 for w in dag["costs"].values()), "invalid cost")
    weights = dag["costs"] if dag["has_costs"] else dict.fromkeys(order, 1)
    longest = {}
    for m in order:
        longest[m] = weights[m] + max((longest[d] for d in graph[m]), default=0)
    # Allocate entire sink closures. Common dependencies are intentionally replayed again.
    sinks = set(graph).difference(d for ds in graph.values() for d in ds)
    shards = [set() for _ in range(min(len(sinks), count))]
    loads = [0] * len(shards)
    for root in sorted(sinks, key=lambda m: (-longest[m], m)):
        i = min(range(len(shards)), key=lambda j: (loads[j], len(shards[j])))
        todo = [root]
        while todo:
            m = todo.pop()
            if m not in shards[i]:
                shards[i].add(m)
                loads[i] += weights[m]
                todo.extend(graph[m])
    return {"fingerprint": dag["fingerprint"], "critical_cost": max(longest.values()),
            "total_cost": sum(weights[m] for m in graph), "shard_costs": loads,
            "repeated_cost": sum(loads) - sum(weights.values()),
            "unit": "build_instructions" if dag["has_costs"] else "module",
            "shards": [[m for m in order if m in group] for group in shards]}


def audit(dag, count, snapshot, receipts, directory):
    """Validate reported module coverage only. Never substitute for kernel acceptance."""
    require(re.fullmatch("[0-9a-f]{64}", snapshot), "invalid artifact manifest digest")
    p = plan(dag, count)
    require(len(receipts) == len(p["shards"]), "missing or extra receipts")
    for i, (mods, r) in enumerate(zip(p["shards"], receipts)):
        require(r["shard"] == i and r["snapshot"] == snapshot and
                r["fingerprint"] == p["fingerprint"] and r["modules"] == mods and
                r["kernel_ok"] is True and r["axioms_ok"] is True and
                r["skipped"] == [] and re.fullmatch("[0-9a-f]{64}", r["log_sha256"]),
                "unverified replay shard " + str(i))
        logfile = Path(directory) / f"shard-{i}.log"
        require(logfile.stat().st_size > 0 and sha(logfile.read_bytes()) == r["log_sha256"],
                "replay log mismatch")
    return {"reported_modules": len(dag["modules"]), "full_acceptance_required": True}


def configs(peers, path, slots):
    require(2 <= len(peers) <= 256 and len(set(peers)) == len(peers), "need distinct peers")
    require(type(slots) is int and 1 <= slots <= 1024, "invalid slots")
    require(re.fullmatch(r"/[A-Za-z0-9_/-]+", path) and "/nero-bench/" in path
            and "//" not in path and not path.endswith("/"), "use isolated /nero-bench/ path")
    networks = [ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")]
    for host in peers:
        require(any(ipaddress.IPv4Address(host) in net for net in networks), "private IPv4 required")
    addrs = [host + ":8765" for host in peers]
    return [f'id = {i}\nn = {slots}\nworker_addr = {json.dumps(addrs)}\n'
            f'lean_project = "{path}/project"\nlean_dag = "{path}/project.dlake"\n'
            f'save_trace = "{path}/peer-{i}.dtrace"\n' for i in range(1, len(peers)+1)]


# Runs over SSH on each peer. Config files with secrets stay on the peer.
REMOTE = """
import hashlib,json,os,pathlib,subprocess,sys,tempfile,tomllib
root, expected, config, phase, limit, executable = sys.argv[1:]
base=pathlib.Path(root)
if base.resolve()!=base or (base/'project').resolve()!=base/'project':
    raise ValueError('non-isolated checkout')
os.chdir(base)
cfg=pathlib.Path('peer.toml')
parsed=tomllib.loads(cfg.read_text())
secret=parsed.pop('secret_key',None)
if not isinstance(secret,str) or not secret.strip() or parsed!=tomllib.loads(config):
    raise ValueError('peer config mismatch or missing secret')
for name in ['project.dlake','project/.lake','project/.lake/build']:
    if (base/name).resolve()!=base/name:
        raise ValueError('shared output path')
# Build refreshes the bundle cache inside the profile.
profile=pathlib.Path('project.dlake').read_bytes()
if phase!='lake' and hashlib.sha256(profile).hexdigest()!=expected:
    raise ValueError('DAG differs from reviewed copy')
if hashlib.sha256(pathlib.Path('bin/distrilake').read_bytes()).hexdigest()!=executable:
    raise ValueError('binary mismatch')
cmd=['./bin/distrilake',phase,'peer.toml'] if phase!='lake' else ['lake','build']
if phase=='pin':
    scratch=tempfile.TemporaryDirectory(dir=base)
    fresh=pathlib.Path(scratch.name)/'fresh.dlake'
    cmd=['./bin/distrilake','profile','project','--out',str(fresh),'--no-cost','--no-resume']
with tempfile.NamedTemporaryFile(dir=base,prefix=phase+'-',delete=False) as log:
    print(log.name,flush=True)
    proc=subprocess.Popen(cmd,cwd='project' if phase=='lake' else '.',start_new_session=True,
                          stdout=log,stderr=subprocess.STDOUT)
    try:
        rc=proc.wait(timeout=int(limit))
    except subprocess.TimeoutExpired:
        import signal
        os.killpg(proc.pid,signal.SIGKILL)
        proc.wait()
        sys.exit(124)
    if not rc and phase=='pin':
        try:
            a,b=json.loads(profile),json.loads(fresh.read_bytes())
        finally:
            scratch.cleanup()
        if any(a[k]!=b[k] for k in ['version','fingerprint','modules']):
            raise ValueError('live checkout differs from approved profile')
    sys.exit(rc)
"""


def run(review, raw, out, dispatch=subprocess.run):
    dag = json.loads(raw, object_pairs_hook=unique)
    gate(review, dag["fingerprint"])
    require(sha(raw) == review["dag_sha256"], "unreviewed DAG")
    require(re.fullmatch("[0-9a-f]{64}", review["binary_sha256"]), "invalid binary digest")
    hosts, path = review["peers"], review["path"]
    conf = configs(hosts, path, review["slots"])
    limit = review["timeout_s"]
    require(type(limit) is int and 1 <= limit <= 86400, "invalid timeout")
    plan(dag, 1)
    require(len(review["expected_modules"]) == len(dag["modules"]) and
            set(review["expected_modules"]) == set(dag["modules"]), "scope mismatch")
    start = time.monotonic()
    with Path(out).open("x", encoding="utf-8") as log:
        def emit(**data):
            print(json.dumps(dict(data, elapsed_s=time.monotonic()-start)), file=log, flush=True)
        emit(review_sha256=sha(json.dumps(review, sort_keys=True).encode()), dag=sha(raw))
        for phase in ("pin", "check", "build", "lake"):
            def job(pair):
                host, config = pair
                command = shlex.join(["python3", "-c", REMOTE, path, sha(raw), config,
                                      phase, str(limit), review["binary_sha256"]])
                try:
                    result = dispatch(["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                                       "-oConnectTimeout=15", host, command], timeout=limit+45,
                                      capture_output=True, text=True, stdin=subprocess.DEVNULL)
                    return host, result.returncode, result.stdout.strip(), result.stderr[-500:]
                except (OSError, subprocess.TimeoutExpired) as err:
                    return host, -1, "", type(err).__name__
            t = time.monotonic()
            with ThreadPoolExecutor(max_workers=len(hosts)) as pool:
                results = list(pool.map(job, zip(hosts, conf)))
            emit(phase=phase, wall_s=time.monotonic()-t, peers=results)
            require(all(row[1] == 0 for row in results), phase+" failed, inspect peers before retry")
        emit(build_ok=True, full_acceptance_required=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["plan", "configs", "run", "audit"])
    cli.add_argument("input", help="review JSON for configs/run, .dlake for plan/audit")
    cli.add_argument("--shards", type=int, default=2)
    cli.add_argument("--dag")
    cli.add_argument("--out")
    cli.add_argument("--snapshot", help="path to frozen artifact manifest")
    cli.add_argument("--receipts")
    args = cli.parse_args()
    data = read(args.input)
    if args.action == "plan":
        answer = plan(data, args.shards)
    elif args.action == "configs":
        answer = configs(data["peers"], data["path"], data["slots"])
    elif args.action == "audit":
        manifest = Path(args.snapshot).read_bytes()
        require(manifest.strip(), "empty snapshot")
        answer = audit(data, args.shards, sha(manifest), read(args.receipts), Path(args.receipts).parent)
    else:
        run(data, Path(args.dag).read_bytes(), args.out)
        return
    print(json.dumps(answer, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
