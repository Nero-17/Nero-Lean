"""Planning and private, provenance-carrying hints. No Lean invocation."""
from contextlib import closing
from graphlib import TopologicalSorter
import json
from pathlib import Path
import re
import sqlite3

import proof_tools as tools
import source_index as index


def priorities(graph, times):
    score = {}
    for name in reversed(list(TopologicalSorter(graph).static_order())):
        score[name] = score.get(name, 0) + max(0.001, times.get(name, 1))
        for dep in graph[name]:
            score[dep] = max(score.get(dep, 0), score[name])
    return score


def category(row, log):
    if row.get("rc") in (-9, 137) or "out of memory" in log.lower():
        return "memory"
    if row.get("rc") == 124:
        return "timeout"
    if re.search("no space left|permission denied|input/output error", log, re.I):
        return "storage"
    if re.search(r"\bsorry(Ax)?\b|never elaborated", log):
        return "integrity"
    return tools.route(log, tools.extract(log))


def isolated(spec, sources):
    return (spec.get("public_only") is True and spec.get("closure_reviewed") is True
            and bool(spec.get("dependencies")) and not spec.get("complete")
            and all(re.match(r"module\s*\n", s) and not re.search(
                r"/-|\b(?:all|meta|unsafe|macro|elab|run_cmd|initialize|private_import)\b", s)
                for s in sources.values()))


def dependency_key(files, full, public, upstream):
    items = sorted((p.name, index.digest(p)) for p in files
                   if not public or not p.name.endswith(".olean.private"))
    if public and any(k.endswith(".olean") for k, _ in items):
        return tools.digest(json.dumps(["interface-v5", upstream, items]))
    return tools.digest(full + str(items))


def remember(spec, entries):
    db = spec.get("knowledge_db")
    if not db:
        return
    with closing(sqlite3.connect(db, timeout=3)) as c, c:
        c.execute("""CREATE TABLE IF NOT EXISTS hints5(
          env TEXT, scope TEXT, revision TEXT, module TEXT, digest TEXT, signature TEXT,
          PRIMARY KEY(env,scope,revision,module,digest,signature))""")
        for module, source in entries:
            digest = tools.digest(source)
            for sig in re.findall(r"(?m)^(?:public +)?(?:theorem|lemma) +[^\n]+?(?= *:=)", source):
                c.execute("INSERT OR IGNORE INTO hints5 VALUES(?,?,?,?,?,?)",
                          (spec["environment"],spec["scope"],spec["revision"],module,digest,sig[:500]))


def hints(spec, query, limit=3):
    db = spec.get("knowledge_db")
    words = list(dict.fromkeys(re.findall(r"[\w.']{3,}",query)))[:8]
    if not db or not Path(db).is_file() or not words:
        return []
    with closing(sqlite3.connect(Path(db).resolve().as_uri()+"?mode=ro",uri=True)) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='hints5'").fetchone():
            return []
        score = "+".join(["(instr(lower(signature),lower(?))>0)"]*len(words))
        c.row_factory = sqlite3.Row
        return [dict(x) for x in c.execute(
            f"SELECT *, {score} AS hits FROM hints5 WHERE env=? AND scope<>? AND hits>0 "
            "ORDER BY hits DESC,rowid DESC LIMIT ?", (*words,spec["environment"],spec["scope"],limit))]
