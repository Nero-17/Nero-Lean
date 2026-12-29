"""NeroLean matched proof-route comparison. Read UTF-8 JSON from a path or "-".

Example input (the scope here is a small replay, not a whole proof):
{"pairs":[{"id":"r1",
 "baseline":{"target":"T","environment":"E","acceptance":"replay",
             "status":"passed","failures":1,"wall_s":9,"cpu_s":14,
             "model_tokens":950,"cached_tokens":300,"tool_tokens":550,"usd":0.03},
 "candidate":{"target":"T","environment":"E","acceptance":"replay",
              "status":"passed","failures":0,"wall_s":6,"cpu_s":16,
              "model_tokens":730,"cached_tokens":400,"tool_tokens":500,"usd":0.02}
}],"setup":{"wall_s":10,"model_tokens":600,"usd":0.05}}

Each pair requires a unique id and two arms. Both must have identical nonempty
target (exact statement + input), environment (versions, resources, model, cache
and tokenization policy), and acceptance (scope + checks) fingerprints. The
caller supplies these and verifies the evidence. The CLI does not execute Lean.
Require status (passed/failed/blocked/partial) and failures (count of failed
attempts including retries). Include all attempts, queues, merges and replays
within the agreed scope. Require wall_s for passed arms. Use elapsed seconds
on the critical path for wall_s and total core-seconds for cpu_s. Never sum
concurrent agent wall times into wall_s. For concurrent portfolios pass one
pre-aggregated pair with actual start-to-finish elapsed time for each arm.

Optional model_tokens is the observed total including cached_tokens (a subset).
tool_tokens is a separate text count that can overlap model_tokens. usd is
actual USD for the specified scope. Omit unknown optional metrics or use null.
No model usage or price is inferred. Optional setup holds one-time incremental
candidate costs excluded from both arms. Set a metric to 0 for known zero setup.

The pooled comparison is a sum over trials, equivalent to serial replay for
wall_s. Percent saved uses the sum of baselines as denominator. Null means no
valid comparison, unknown metric, or undefined ratio. Net savings deduct setup
once. Break-even counts repetitions of the entire trial mix at the observed
gross savings, rounded up to at least one. It requires known setup and positive
gross savings. A non-passing arm suppresses all pooled savings. Per-pair results
remain visible. Exit 0 for all passed, 1 for incomplete and 2 for invalid input.
"""

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import sys


MATCH = ("target", "environment", "acceptance")
METRICS = ("wall_s", "cpu_s", "model_tokens", "cached_tokens", "tool_tokens", "usd")
SIDES = ("baseline", "candidate")


def check_keys(obj, allowed, where):
    if not isinstance(obj, dict):
        raise ValueError(f"{where} must be an object")
    unexpected = set(obj).difference(allowed)
    if unexpected:
        raise ValueError(f"{where}: unexpected fields {sorted(unexpected)}")


def name(obj, key, where):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{where}: invalid or missing {key}")
    return value


def validate_metrics(obj, where):
    for field in (*METRICS, "failures"):
        value = obj.get(field)
        if value is None:
            continue
        types = (int,) if field.endswith("_tokens") or field == "failures" else (int, float)
        if type(value) not in types or value < 0 or not math.isfinite(value):
            raise ValueError(f"{where}: invalid {field}")
    cached = obj.get("cached_tokens")
    total = obj.get("model_tokens")
    if cached is not None and total is not None and cached > total:
        raise ValueError(f"{where}: cached_tokens exceeds model_tokens")


def validate_pair(pair, index):
    check_keys(pair, ("id", *SIDES), f"pairs[{index}]")
    key = name(pair, "id", f"pairs[{index}]")
    for side in SIDES:
        arm = pair.get(side)
        where = f"{key}.{side}"
        check_keys(arm, (*MATCH, "status", "failures", *METRICS), where)
        for field in MATCH:
            if name(arm, field, where) != pair["baseline"][field]:
                raise ValueError(f"{key}: {field} mismatch")
        status = name(arm, "status", where)
        if status not in ("passed", "failed", "blocked", "partial"):
            raise ValueError(f"{where}: unknown status")
        validate_metrics(arm, where)
        if arm.get("failures") is None or (status == "failed" and not arm["failures"]):
            raise ValueError(f"{where}: supply failures including failed attempts")
        if status == "passed" and arm.get("wall_s") is None:
            raise ValueError(f"{where}: missing wall_s")
    return key


def number(x):
    if x is None:
        return None
    return int(x) if x.denominator == 1 else float(x)


def total(arms, metric):
    values = [arm.get(metric) for arm in arms]
    if None in values:
        return None
    # Decimal input such as 0.3 - 0.2 must not round a break-even count up.
    return sum(Fraction(str(value)) for value in values)


def summarize(pairs, setup=None):
    arms = {side: [pair[side] for pair in pairs] for side in SIDES}
    complete = all(a["status"] == "passed" for group in arms.values() for a in group)
    result = {
        "complete": complete,
        "failures": {s: sum(a["failures"] for a in arms[s]) for s in SIDES},
        "metrics": {},
    }
    for metric in METRICS:
        old, new = (total(arms[s], metric) for s in SIDES)
        saved = old - new if complete and None not in (old, new) else None
        row = {"baseline": number(old), "candidate": number(new),
               "saved": number(saved),
               "saved_pct": number(100 * saved / old) if old and saved is not None else None}
        if setup is not None:
            extra = total([setup], metric)
            net = saved - extra if None not in (saved, extra) else None
            payback = None
            if net is not None and saved > 0:
                payback = max(1, math.ceil(extra / saved))
            row.update(setup=number(extra), net_saved=number(net),
                       net_saved_pct=number(100 * net / old) if old and net is not None else None,
                       break_even_batches=payback)
        result["metrics"][metric] = row
    return result


def compare(data):
    """Compare paired observations, suppressing savings on incomplete pairs."""
    check_keys(data, ("pairs", "setup"), "input")
    pairs = data.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("pairs must be a nonempty array")
    setup = data.get("setup", {})
    check_keys(setup, METRICS, "setup")
    validate_metrics(setup, "setup")
    seen = set()
    reports = []
    for i, pair in enumerate(pairs):
        key = validate_pair(pair, i)
        if key in seen:
            raise ValueError(f"duplicate id {key}")
        seen.add(key)
        reports.append({"id": key, **{k: pair["baseline"][k] for k in MATCH},
                        "status": {s: pair[s]["status"] for s in SIDES},
                        **summarize([pair])})
    return {"pairs": reports, "pooled": summarize(pairs, setup),
            "wall_basis": "sum of trial elapsed seconds (serial equivalent)"}


def unique_object(items):
    obj = {}
    for key, value in items:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", help="JSON file or - for stdin")
    args = parser.parse_args()
    try:
        data = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
        report = compare(json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_object))
        print(json.dumps(report, indent=2, allow_nan=False))
    except (ValueError, OSError, OverflowError) as error:
        parser.error(str(error))
    return 0 if report["pooled"]["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
