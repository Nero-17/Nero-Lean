"""NeroLean 2. Build a review packet from a graph or a small flat Lean file."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from audit import audit, packet, scope
from cost import unique_object
from splitter import split
from routes import explore


def prefix(expr):
    """Read simple leading ∀/∃ binders only, refusing unsupported syntax."""
    if any(tok in expr for tok in ("--", "/-", "∃!", "∃ᶠ", "∀ᶠ")):
        raise ValueError("unsupported notation in quantifier prefix")
    expr = expr.strip()
    result = []
    while expr.startswith(("∀", "∃")):
        group, sep, expr = expr.partition(",")
        kind = "forall" if group[0] == "∀" else "exists"
        raw = group[1:].strip()
        if raw.startswith("(") and raw.endswith(")"):
            raw = raw[1:-1]
        ids, colon, typ = raw.partition(":")
        if not sep or not ids.split() or (colon and not re.fullmatch(r"\s*[\w.]+(?: +[\w.]+)*\s*", typ)):
            raise ValueError("unsupported quantifier syntax")
        for var in ids.split():
            if not re.fullmatch(r"[^\W\d_][\w']*", var):
                raise ValueError("use simple bound names")
            result.append(kind + ":" + var)
        expr = expr.strip()
    if not expr or re.search(r"[∀∃]|\b(?:Exists|forall)\b", expr):
        raise ValueError("nested quantifiers require manual review")
    scope(result)
    return result


def load_graph(path, targets=None):
    src = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".lean":
        _, declarations = split(src)
        if not declarations:
            raise ValueError("no flat declarations")
        return {"targets": targets or [list(declarations)[-1]],
                "nodes": [{"id": k, "deps": v["needs"], "statement": v["type"],
                           "status": "open"} for k, v in declarations.items()]}
    graph = json.loads(src, object_pairs_hook=unique_object)
    if targets:
        graph["targets"] = targets
    for n in graph["nodes"]:
        if "expected_type" in n and "lean_type" in n:
            for field, source in (("expected_quantifiers", "expected_type"),
                                  ("quantifiers", "lean_type")):
                if field not in n and n[source].lstrip().startswith(("∀", "∃")):
                    n[field] = prefix(n[source])
    return graph


def prepare(graph, target):
    a = audit(graph)
    if target not in graph["targets"]:
        raise ValueError("select a declared target")
    routes = explore(graph, target)
    return {"audit": a, "task": packet(graph, target), "routes": routes,
            "notice": "Manifest review only. Check actual Lean types, imports, axioms and replay."}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("--target", action="append", help="select target(s) instead of defaults")
    p.add_argument("--out", type=Path, required=True, help="fresh report directory")
    args = p.parse_args()
    try:
        before = args.input.read_bytes()
        graph = load_graph(args.input, args.target)
        report = audit(graph)
        if before != args.input.read_bytes():
            raise ValueError("input changed")
        args.out.mkdir(parents=True, exist_ok=False)
        def save(name, obj):
            (args.out / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
        save("manifest.json", graph)
        save("audit.json", report)
        for i, t in enumerate(graph["targets"]):
            r = explore(graph, t)
            dest = args.out / f"task-{i:03}"
            dest.mkdir()
            save(dest.relative_to(args.out) / "task.json", packet(graph, t))
            save(dest.relative_to(args.out) / "methods.json", r["methods"])
            for kind, prompt in r["packets"].items():
                (dest / (kind + ".txt")).write_text(prompt, encoding="utf-8")
            for v in r["candidates"]:
                (dest / (v["name"] + ".lean")).write_text(v["source"], encoding="utf-8")
        pin = hashlib.sha256(before).hexdigest()
        save("input.json", {"sha256": pin, "targets": graph["targets"]})
        print(json.dumps({"sha256": pin, "gate": report["gate"]}))
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as err:
        p.error(str(err))


if __name__ == "__main__":
    main()
