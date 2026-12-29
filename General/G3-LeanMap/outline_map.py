"""Compile a paper outline without touching the ledger or starting workers."""
import re
from graphlib import TopologicalSorter, CycleError


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _text(value, field):
    _check(isinstance(value, str) and 0 < len(value.strip()) <= 512
           and value.isprintable(), "invalid " + field)
    return value


def _children(node, field):
    items = node.get(field)
    _check(isinstance(items, list) and items, "empty or invalid " + field)
    seen = set()
    for item in items:
        _check(isinstance(item, dict), "invalid entry in " + field)
        key = _text(item.get("id"), field + ".id")
        _check(re.fullmatch(r"[A-Za-z0-9_-]+", key), "unsafe id " + key)
        _check(key not in seen, "duplicate id " + key)
        seen.add(key)
        yield key, item


def compile_map(m):
    _check(isinstance(m, dict), "expected paper map")
    for field in ("project", "owner", "version", "host", "verifier"):
        _text(m.get(field), field)
    managers = {"/root": None}
    groups, tasks, graph, outputs = {}, [], {}, set()
    counts = dict(sections=0, subsections=0, results=0)

    def walk(node, parent, level):
        field = ("sections", "subsections", "results")[level]
        for name, child in _children(node, field):
            path = _text(parent + "/" + name, "manager path")
            managers[path] = parent
            counts[field] += 1
            if level < 2:
                walk(child, path, level + 1)
                continue
            lead = managers[parent]
            groups[path] = dict(section=lead.split("/")[-1],
                                subsection=parent.split("/")[-1],
                                lead=lead, sublead=parent, author=path)
            source = _text(child.get("source"), "source")
            for key, row in _children(child, "work"):
                _check(key not in graph, "duplicate task " + key)
                for k in ("task", "target", "hints", "inputs", "output", "acceptance"):
                    _text(row.get(k), k)
                output = row["output"]
                _check(re.fullmatch(r"work/(?:[\w.-]+/)*[\w.-]+\.lean", output)
                       and not any(p in (".", "..") for p in output.split("/")),
                       "unsafe output " + output)
                _check(output.casefold() not in outputs, "output collision " + output)
                outputs.add(output.casefold())
                deps = row.get("deps")
                _check(isinstance(deps, list) and all(isinstance(d, str) for d in deps)
                       and len(deps) == len(set(deps)), "invalid deps " + key)
                graph[key] = list(deps)
                priority = row.get("priority", 0)
                _check(type(priority) is int, "invalid priority " + key)
                _check(type(row.get("seconds")) is int and row["seconds"] > 0,
                       "invalid seconds " + key)
                _check(row.get("kind", "proof") in ("proof", "join", "support"),
                       "invalid kind " + key)
                tasks.append(dict(row, group=path, source=source, deps=list(deps),
                                  priority=priority))

    walk(m, "/root", 0)
    for key, deps in graph.items():
        for dep in deps:
            _check(dep in graph, f"unknown dependency {key} -> {dep}")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise ValueError("dependency cycle " + " -> ".join(exc.args[1])) from exc
    counts.update(workers=len(tasks), managers=len(managers),
                  total=len(tasks) + len(managers))
    return dict(managers=managers, groups=groups, tasks=tasks, counts=counts)
