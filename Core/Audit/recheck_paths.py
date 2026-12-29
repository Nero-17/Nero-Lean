"""Read-only joint recheck plan from a reviewed local dependency graph."""
import argparse
import json
from graphlib import TopologicalSorter
from pathlib import Path


def plan(graph, changed, targets, limit=None):
    if not isinstance(graph, dict) or not changed or not targets:
        raise ValueError("need graph, changed modules and targets")
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("invalid batch limit")
    roots = set(changed)
    pending = list(targets)
    sub = {}
    while pending:
        name = pending.pop()
        if name in sub:
            continue
        deps = graph.get(name)
        if not isinstance(name, str) or not name or not isinstance(deps, list):
            raise ValueError(f"missing or invalid node {name}")
        if not all(isinstance(d, str) and d for d in deps) or len(set(deps)) != len(deps):
            raise ValueError(f"invalid dependencies of {name}")
        sub[name] = sorted(deps)
        pending.extend(deps)
    if roots - sub.keys():
        raise ValueError(f"changes outside target closure: {sorted(roots - sub.keys())}")
    affected = {}
    for name in TopologicalSorter(sub).static_order():
        parents = [d for d in sub[name] if d in affected]
        if parents or name in roots:
            affected[name] = parents
    if set(targets) - affected.keys():
        raise ValueError("target not reached from any changed module")
    return dict(order=list(affected), predecessors=affected,
                boundary=sorted({d for n in affected for d in sub[n] if d not in affected}),
                over_limit=limit is not None and len(affected) > limit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    print(json.dumps(plan(**json.loads(args.ledger.read_text(encoding="utf-8-sig")))))
