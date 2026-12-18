"""Read-only navigation and content-addressed dependency records."""
from contextlib import closing
import difflib
import json
import hashlib
import re
import sqlite3
from pathlib import Path
from collections import deque


def digest(path, db=None):
    path = Path(path).resolve(strict=True)
    def identity():
        st = path.stat()
        return str((path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
    key = identity()
    if db:
        row = db.execute("select hash from files where id=?", (key,)).fetchone()
        if row:
            return row[0]
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    if key != identity():
        raise ValueError("file changed during hash")
    if db:
        db.execute("insert or replace into files values (?,?)", (key, h.hexdigest()))
    return h.hexdigest()


def signature(paths, database):
    with closing(sqlite3.connect(database, timeout=30)) as db, db:
        db.execute("create table if not exists files(id text primary key, hash text)")
        rows = []
        for p in sorted(map(Path, paths)):
            if p.is_dir():
                entries = sorted(x for x in p.rglob("*") if x.is_file())
                if not entries:
                    raise ValueError("empty dependency directory")
            else:
                entries = [p]
            rows.extend((str(x.resolve()), digest(x, db)) for x in entries)
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def impact(graph, start, end=None):
    reverse = {}
    for m, deps in graph.items():
        for d in deps:
            reverse.setdefault(d, []).append(m)
    queue = deque([[start]])
    paths = {start: [start]}
    while queue:
        path = queue.popleft()
        for m in reverse.get(path[-1], []):
            if m not in paths:
                paths[m] = path + [m]
                queue.append(paths[m])
    return paths.get(end, []) if end else paths


def lookup(roots, query, database, budget=900, body=False, module=None):
    terms = query.lower().split()
    if not terms or not 1 <= budget <= 20000:
        raise ValueError("invalid query or budget")
    decl = re.compile(r"(?m)^[ \t]*(?:(?:private|noncomputable|protected|unsafe|local|scoped)\s+)*(?:theorem|lemma|def|instance|class|structure|inductive|abbrev|axiom)\s+([\w'.]+)")
    matches = []
    with closing(sqlite3.connect(database, timeout=30)) as db, db:
        db.execute("create table if not exists decls(id text primary key, data text)")
        db.execute("create table if not exists files(id text primary key, hash text)")
        for root in map(Path, roots):
            for p in sorted(root.rglob("*.lean")):
                if ".lake" in p.relative_to(root).parts:
                    continue
                mod = ".".join(p.relative_to(root).with_suffix("").parts)
                if module and mod != module:
                    continue
                key = digest(p, db)
                row = db.execute("select data from decls where id=?", (key,)).fetchone()
                if row:
                    items = json.loads(row[0])
                else:
                    text = p.read_text(encoding="utf8")
                    items = []
                    line, last = 1, 0
                    for m in decl.finditer(text):
                        line += text.count("\n", last, m.start())
                        last = m.start()
                        items.append((m[1], line, text[last:last+300].split(":=")[0].strip()))
                    db.execute("insert or replace into decls values(?,?)", (key, json.dumps(items)))
                for name, line, header in items:
                    exact = name.lower() == terms[0].split(".")[-1] or name.lower() == terms[0]
                    if all(t in (mod+" "+header).lower() for t in terms) or (exact and len(terms)==1):
                        rank = 3 if exact else 2
                    elif len(terms)==1 and abs(len(name)-len(query)) <= 3:
                        rank = difflib.SequenceMatcher(None, name.lower(), terms[0]).ratio()
                        if rank < .77:
                            continue
                    else:
                        continue
                    matches.append((-rank, str(p), line, header))
    result = ""
    for _, path, line, header in sorted(matches):
        if body:
            header = "\n".join(Path(path).read_text(encoding="utf8").splitlines()[line-1:line+15])
        result += f"{path}:{line} {header}\n"
        if len(result) >= budget:
            break
    return result[:budget]
