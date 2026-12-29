"""Run reviewed strategy probes on the authorized Lean host, inside a Lake project."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import time

from join import ALLOWED
from nero import load_graph, prepare


def acceptable(code, log):
    if code != 0 or re.search(r"\b(?:sorry|admit|sorryAx|native_decide)\b|error:", log):
        return False
    # Lean may wrap the three standard axiom names for long declarations.
    log = re.sub(r",\r?\n[ \t]+(?=[\w.]+[,\]])", ", ", log)
    prefix = "'neroRouteProbe' "
    lines = [s[len(prefix):] for s in log.splitlines() if s.startswith(prefix)]
    if len(lines) != 1:
        return False
    if lines[0] == "does not depend on any axioms":
        return True
    m = re.fullmatch(r"depends on axioms: \[([^\]]+)\]", lines[0])
    return bool(m and set(x.strip() for x in m[1].split(",")) <= ALLOWED)


def search(graph, target, out, timeout=30, exhaustive=False):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("expected a positive finite timeout")
    result = prepare(graph, target)
    candidates = result["routes"]["candidates"]
    if not candidates:
        raise ValueError("supply the closed lean_type for this target")
    node = next(n for n in graph["nodes"] if n["id"] == target)
    if "expected_type" in node and node["expected_type"] != node["lean_type"]:
        raise ValueError("resolve target type drift first")
    if any(x["node"] == target and x["code"] in
           {"quantifier_scope", "missing_quantifier_contract", "extra_assumption"}
           for x in result["audit"]["findings"]):
        raise ValueError("review the target contract first")
    out.mkdir(parents=True, exist_ok=False)
    report = {"target": target, "gate": result["audit"]["gate"][target],
              "scope": "isolated tactic probe only", "attempts": [], "hits": []}
    for item in candidates:
        path = out / (item["name"] + ".lean")
        source = item["source"].encode()
        path.write_bytes(source)
        start = time.monotonic()
        try:
            p = subprocess.run(["lake", "env", "lean", str(path.resolve())],
                               timeout=timeout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            code, raw = p.returncode, p.stdout
        except subprocess.TimeoutExpired as err:
            code, raw = None, err.stdout or b""
        elapsed = time.monotonic() - start
        path.with_suffix(".log").write_bytes(raw)
        if path.read_bytes() != source:
            raise ValueError("probe changed during execution")
        hit = acceptable(code, raw.decode("utf8", "replace"))
        report["attempts"].append(dict(tactic=item["tactic"], file=path.name,
            sha256=hashlib.sha256(source).hexdigest(), wall_s=elapsed, returncode=code,
            timed_out=code is None, hit=hit))
        if hit:
            report["hits"].append(path.name)
        (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        if hit and not exhaustive:
            break
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("--target", required=True)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--timeout", type=float, default=30, help="per attempt, seconds")
    p.add_argument("--all", action="store_true", help="continue after a hit")
    args = p.parse_args()
    try:
        g = load_graph(args.graph, [args.target])
        r = search(g, args.target, args.out, args.timeout, args.all)
        print(json.dumps(r))
        raise SystemExit(0 if r["hits"] else 1)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        p.error(str(e))
