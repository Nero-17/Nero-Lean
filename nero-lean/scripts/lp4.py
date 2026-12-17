"""Nero-Lean • portable LeanPilot 4 task preparation for trusted files."""

import argparse
import hashlib
import json
import re
from pathlib import Path as P


def sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def clean(s):
    if re.search(
        r"(?m)\b(sorry|admit|axiom|sorryAx|native_decide|unsafe|opaque)\b|^#", s
    ):
        raise ValueError("unsupported command or placeholder")


def contract(header, extra=""):
    depth = 0
    for i, c in enumerate(header):
        depth += int(c in "([{⦃") - int(c in ")]}⦄")
        if c == ":" and not depth:
            args = (extra + " " + header[:i]).strip()
            return ("∀ " + args + ", " if args else "") + header[i + 1 :].strip()
    raise ValueError("need explicit type")


def split(s, extras=None, deps=None):

    clean(s)
    if re.search(r"(?m)^(?:section|namespace|end|include|omit)\b", s):
        raise ValueError("use a flat fragment with explicit parameters")
    extras = extras or {}
    blocks = list(
        re.finditer(
            r"(?m)^(?:(?:private )?(?:theorem|lemma) (?P<name>[\w\x27]+)\b|(?P<fixed>(?:end|variable|def|noncomputable def|open|namespace|section|include|omit|set_option|abbrev|structure)\b))",
            s,
        )
    )
    names = [m["name"] for m in blocks if m["name"]]
    if not names or len(set(x.casefold() for x in names)) != len(names):
        raise ValueError("need unique simple names")
    if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", x) for x in names):
        raise ValueError("simple ASCII names required")
    if deps is not None and set(deps) != set(names):
        raise ValueError("provide direct dependencies for every declaration")
    parts = []
    nodes = {}
    context = ""
    for i, m in enumerate(blocks):
        a, b = m.start(), blocks[i + 1].start() if i + 1 < len(blocks) else len(s)
        if not i:
            context = s[:a]
            parts.append(context)
        k = m["name"]
        if not k:
            context += s[a:b]
            parts.append(s[a:b])
            continue
        head, sep, body = s[m.end() : b].partition(":=")
        if (
            not sep
            or re.search(r"(?m)^[^\s-]", body[1:])
            and body.startswith("\n")
            and re.search(r"(?m)^\w", body)
        ):
            raise ValueError("unsupported boundary " + k)
        header = s[a : m.end()] + head + sep
        used = [
            x
            for x in names
            if re.search(r"(?<![\w'])" + re.escape(x) + r"(?![\w'])", head + body)
        ]
        if deps is not None:
            used = deps[k]
        if any(x not in nodes for x in used):
            raise ValueError("cycle, forward or self reference " + k)
        local = "".join(
            "variable (" + x + " : " + nodes[x]["type"] + ")\ninclude " + x + "\n"
            for x in used
        )
        typ = contract(head, extras.get(k, ""))
        scoped = re.search(r"(?m)^include [^\n]+ in\s*\Z", context)
        prefix = (
            (context[: scoped.start()] if scoped else context)
            + "\nsection\n"
            + local
            + (scoped[0] if scoped else "")
            + header
        )
        if scoped:
            context = context[: scoped.start()]
        nodes[k] = dict(type=typ, needs=used, signature=sha(header), prefix=prefix)
        parts.extend([header, {"body": k}])
        nodes[k]["body"] = body
    return parts, nodes


def freeze(src, d, options):
    parts, nodes = split(src, **options)
    d.mkdir(parents=True, exist_ok=False)
    jobs = []
    for k, n in nodes.items():
        (d / (k + ".body")).write_text(n.pop("body"), encoding="utf-8")
        (d / (k + ".task")).write_text(n["prefix"], encoding="utf-8")
        jobs.append(
            dict(
                name=k,
                owner="",
                status="ready",
                accept="conditional then merged",
                **{a: n[a] for a in ["needs", "signature"]},
            )
        )
    payload = json.dumps(
        dict(original=sha(src), parts=parts, nodes=nodes), ensure_ascii=False
    )
    (d / "freeze.json").write_text(payload, encoding="utf-8")
    (d / "jobs.json").write_text(json.dumps(jobs, indent=2), encoding="utf-8")
    return sha(payload)


def assemble(d, pin):
    payload = (d / "freeze.json").read_text(encoding="utf-8")
    if sha(payload) != pin:
        raise ValueError("contract drift")
    spec = json.loads(payload)
    bodies = {
        k: (d / (k + ".body")).read_text(encoding="utf-8").rstrip() + "\n\n"
        for k in spec["nodes"]
    }
    for body in bodies.values():
        clean(body)
        if not body.strip() or re.search(r"(?m)^\S", body):
            raise ValueError("expect indented proof")
    tasks = {k: v["prefix"] + bodies[k] + "end\n" for k, v in spec["nodes"].items()}
    merged = "".join(
        x if isinstance(x, str) else bodies[x["body"]] for x in spec["parts"]
    )
    return spec, tasks, merged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    ops = parser.add_subparsers(dest="op", required=True)
    make = ops.add_parser("freeze")
    make.add_argument("source", type=P)
    make.add_argument("folder", type=P)
    make.add_argument("--options", type=P)
    join = ops.add_parser("assemble")
    join.add_argument("folder", type=P)
    join.add_argument("pin")
    args = parser.parse_args()
    if args.op == "freeze":
        options = (
            json.loads(args.options.read_text(encoding="utf-8")) if args.options else {}
        )
        print(freeze(args.source.read_text(encoding="utf-8-sig"), args.folder, options))
        return
    _, tasks, merged = assemble(args.folder, args.pin)
    out = args.folder / "tasks"
    out.mkdir(exist_ok=True)
    for name, task in tasks.items():
        (out / (name + ".lean")).write_text(task, encoding="utf-8")
    (args.folder / "Merged.lean").write_text(merged, encoding="utf-8")
    print(f"Prepared {len(tasks)} tasks and merged source. Lean verification required.")


if __name__ == "__main__":
    main()
