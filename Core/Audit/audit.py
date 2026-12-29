"""NeroLean 2. Audit declared proof dependencies. No Lean execution."""
import argparse
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path


def name(s):
    if not isinstance(s, str) or not s.strip() or s != s.strip():
        raise ValueError(f"invalid name: {s!r}")
    return s


def names(xs):
    if not isinstance(xs, list) or len(set(map(name, xs))) != len(xs):
        raise ValueError(f"expected unique strings: {xs!r}")
    return xs


def scope(order):
    """For each existential record exactly which universals precede it."""
    universals, result, seen = set(), {}, set()
    for token in names(order):
        kind, sep, var = token.partition(":")
        if not sep or kind not in ("forall", "exists") or name(var) in seen:
            raise ValueError(f"invalid or shadowed quantifier {token}")
        seen.add(var)
        if kind == "forall":
            universals.add(var)
        else:
            result[var] = universals.copy()
    return universals, result


def audit(data):
    nodes = {}
    for n in data["nodes"]:
        key = name(n["id"])
        if key in nodes or n.get("status") not in {"verified", "conditional", "open"}:
            raise ValueError(f"duplicate or invalid node: {key}")
        name(n["statement"].strip())
        for field in ("deps", "requires", "provides", "assumptions"):
            names(n.get(field, []))
        for slot, origin in n.get("witnesses", {}).items():
            name(slot)
            name(origin)
        nodes[key] = n
    targets = names(data["targets"])
    edges = {k: n.get("deps", []) for k, n in nodes.items()}
    missing = (set(targets) | {x for ds in edges.values() for x in ds}) - nodes.keys()
    if missing or not targets:
        raise ValueError(f"empty targets or unknown IDs: {sorted(missing)}")
    try:
        order = list(TopologicalSorter(edges).static_order())
    except CycleError as err:
        raise ValueError("cycle: " + " -> ".join(err.args[1])) from err

    allowed = set(names(data.get("allowed_assumptions", [])))
    affected = {k: set() for k in order}
    for t in targets:
        affected[t].add(t)
    for k in reversed(order):
        for d in edges[k]:
            affected[d].update(affected[k])
    facts = sorted({f for n in nodes.values() for f in n.get("requires", [])})
    bits = {f: 1 << i for i, f in enumerate(facts)}
    possible, discharged, clean = {}, {}, {}
    findings, slots = [], defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for k in order:
        n = nodes[k]
        inherited = proven = 0
        for d in edges[k]:
            inherited |= possible[d]
            proven |= discharged[d]
        start = len(findings)

        def issue(code, detail):
            findings.append({"node": k, "code": code, "detail": detail,
                             "targets": sorted(affected[k])})

        for fact in n.get("requires", []):
            if not inherited & bits[fact]:
                issue("missing_provider", fact)
            elif not proven & bits[fact]:
                issue("unproved_requirement", fact)
        for assumption in sorted(set(n.get("assumptions", [])) - allowed):
            issue("extra_assumption", assumption)
        if "expected_quantifiers" in n or "quantifiers" in n:
            if not {"expected_quantifiers", "quantifiers"} <= n.keys():
                issue("missing_quantifier_contract", k)
            elif scope(n["expected_quantifiers"]) != scope(n["quantifiers"]):
                issue("quantifier_scope", [n["expected_quantifiers"], n["quantifiers"]])
        if n.get("expected_type") is not None and n.get("lean_type") != n["expected_type"]:
            issue("type_drift", n.get("lean_type"))
        for t in affected[k]:
            for slot, origin in n.get("witnesses", {}).items():
                slots[t][slot][origin].append(k)
        clean[k] = (n["status"] == "verified" and start == len(findings)
                    and all(clean[d] for d in edges[k]))
        own = sum(bits.get(f, 0) for f in n.get("provides", []))
        possible[k] = inherited | own
        discharged[k] = proven | (own if clean[k] else 0)

    for t, by_slot in slots.items():
        for slot, origins in by_slot.items():
            if len(origins) > 1:
                findings.append({"node": t, "targets": [t], "code": "witness_conflict",
                                 "detail": {"slot": slot, "origins": dict(origins)}})
    bad_targets = {t for f in findings for t in f["targets"]}
    blockers = {f["node"] for f in findings}
    rank = sorted((k for k in order if affected[k] and
                   (nodes[k]["status"] != "verified" or k in blockers)),
                  key=lambda k: (-len(affected[k]), nodes[k]["status"] != "open", k))
    return {
        "gate": {t: "ready_for_lean_check" if clean[t] and t not in bad_targets
                 else "blocked" for t in targets},
        "ranked": [{"id": k, "targets": sorted(affected[k]),
                    "count": len(affected[k]), "status": nodes[k]["status"]} for k in rank],
        "unused": sorted(k for k in order if not affected[k]),
        "findings": findings,
        "order": [k for k in order if affected[k]],
    }


def packet(data, key):
    result = audit(data)
    nodes = {n["id"]: n for n in data["nodes"]}
    n = nodes[key]
    if key not in result["order"]:
        raise ValueError("task outside the target dependencies")
    fields = ("id", "statement", "lean_type", "witnesses", "provides", "status",
              "assumptions", "quantifiers", "expected_quantifiers", "requires")
    context = {f: data[f] for f in ("scope", "acceptance", "imports", "allowed", "public_inputs") if f in data}
    return {**context, "task": n, "allowed_assumptions": data.get("allowed_assumptions", []),
            "premises": [{f: nodes[d][f] for f in fields if f in nodes[d]}
                         for d in n.get("deps", [])],
            "issues": [f for f in result["findings"] if f["node"] == key]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("--packet", metavar="ID", help="return a direct-premise task packet")
    p.add_argument("--strict", action="store_true", help="exit 1 for any blocked target")
    args = p.parse_args()
    try:
        data = json.loads(args.graph.read_text(encoding="utf-8-sig"))
        report = audit(data)
        print(json.dumps(packet(data, args.packet) if args.packet else report,
                         ensure_ascii=False, indent=2))
        if args.strict and "blocked" in report["gate"].values():
            raise SystemExit(1)
    except (KeyError, TypeError, ValueError, OSError, AttributeError) as err:
        p.error(str(err))
