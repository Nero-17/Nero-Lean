"""Internal NeroLean queue. Only the verifier may mark an attempt successful."""
from contextlib import contextmanager, closing
import json
from pathlib import Path
import secrets
import sqlite3
import time


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":"))


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("nonempty string required")
    return value


def _deadline(now, lease_s):
    if type(lease_s) not in (int, float) or not 0 < lease_s < float("inf"):
        raise ValueError("positive finite lease required")
    return now + lease_s


_DDL = """
CREATE TABLE IF NOT EXISTS n7_jobs(
 scope TEXT, id TEXT, target TEXT, spec TEXT, priority INTEGER,
 budget INTEGER, state TEXT, ready_at REAL, attempt INTEGER DEFAULT 0,
 worker TEXT, token TEXT, deadline REAL, receipt TEXT,
 PRIMARY KEY(scope,id));
CREATE INDEX IF NOT EXISTS n7_next ON n7_jobs(scope,state,priority DESC,ready_at);
CREATE INDEX IF NOT EXISTS n7_group ON n7_jobs(scope,target,state);
CREATE UNIQUE INDEX IF NOT EXISTS n7_lease ON n7_jobs(token) WHERE token IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS n7_first ON n7_jobs(scope,target) WHERE state='passed';
CREATE TABLE IF NOT EXISTS n7_deps(
 scope TEXT, id TEXT, parent TEXT, PRIMARY KEY(scope,id,parent));
CREATE INDEX IF NOT EXISTS n7_children ON n7_deps(scope,parent,id);
CREATE TABLE IF NOT EXISTS n7_events(
 seq INTEGER PRIMARY KEY, scope TEXT, ts REAL, id TEXT, target TEXT,
 event TEXT, worker TEXT, attempt INTEGER, receipt TEXT);
CREATE INDEX IF NOT EXISTS n7_log ON n7_events(scope,seq);
CREATE INDEX IF NOT EXISTS n7_last ON n7_events(scope,id,seq);
"""

_READY = """NOT EXISTS (
 SELECT 1 FROM n7_deps d WHERE d.scope=j.scope AND d.id=j.id AND NOT EXISTS (
 SELECT 1 FROM n7_jobs p WHERE p.scope=d.scope AND p.target=d.parent
 AND p.state='passed'))"""


class Queue:
    def __init__(self, path, project, revision):
        self.scope = _json([_name(project), _name(revision)])
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("WAL unavailable")
            db.executescript(_DDL)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def _tx(self):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db, time.time()

    def _event(self, db, now, id, event, receipt=None):
        db.execute("""INSERT INTO n7_events(scope,ts,id,target,event,worker,attempt,receipt)
                      SELECT scope,?,id,target,?,worker,attempt,? FROM n7_jobs
                      WHERE scope=? AND id=?""", (now, event, receipt, self.scope, id))

    def submit(self, id, payload, deps=(), *, target=None, priority=0, max_attempts=3):
        return bool(self.submit_many([dict(id=id, payload=payload, deps=deps,
                        target=target, priority=priority, max_attempts=max_attempts)]))

    def submit_many(self, jobs):
        with self._tx() as (db, now):
            return sum(self._insert(db, now, **job) for job in jobs)

    def _insert(self, db, now, id, payload, deps=(), *, target=None, priority=0, max_attempts=3):
        _name(id)
        target = id if target is None else _name(target)
        if type(priority) is not int or type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("integer priority and positive integer max_attempts required")
        if isinstance(deps, str):
            raise ValueError("deps must be a collection of target names")
        deps = sorted(set(map(_name, deps)))
        if target in deps:
            raise ValueError("self dependency")
        spec = _json(dict(payload=payload, deps=deps, target=target,
                          priority=priority, max_attempts=max_attempts))
        key = self.scope, id
        old = db.execute("SELECT spec FROM n7_jobs WHERE scope=? AND id=?", key).fetchone()
        if old:
            if old[0] != spec:
                raise ValueError(f"immutable job changed: {id}")
            return 0
        won = db.execute("SELECT 1 FROM n7_jobs WHERE scope=? AND target=? AND state='passed'",
                         (self.scope, target)).fetchone()
        state = "cancelled" if won else "queued"
        db.executemany("INSERT INTO n7_deps VALUES(?,?,?)", ((*key, d) for d in deps))
        db.execute("""INSERT INTO n7_jobs(scope,id,target,spec,priority,budget,state)
                      VALUES(?,?,?,?,?,?,?)""", (*key, target, spec, priority, max_attempts, state))
        if not won:
            db.execute("UPDATE n7_jobs AS j SET ready_at=? WHERE scope=? AND id=? AND " +
                       _READY, (now, *key))
        self._event(db, now, id, state)
        return 1

    def _release(self, db, now, job, state, receipt=None):
        db.execute("""UPDATE n7_jobs SET state=?, ready_at=?, receipt=?, worker=NULL,
                      token=NULL,deadline=NULL WHERE scope=? AND id=?""",
                   (state, now if state == "queued" else None, receipt, self.scope, job["id"]))

    def _recover(self, db, now):
        rows = db.execute("""SELECT * FROM n7_jobs WHERE scope=? AND state='running'
                             AND deadline<=?""", (self.scope, now)).fetchall()
        for job in rows:
            state = "queued" if job["attempt"] < job["budget"] else "failed"
            self._event(db, now, job["id"], "expired_" + state)
            self._release(db, now, job, state)
        return len(rows)

    def recover(self):
        with self._tx() as (db, now):
            return self._recover(db, now)

    def claim(self, worker, lease_s=120):
        _name(worker)
        with self._tx() as (db, now):
            deadline = _deadline(now, lease_s)
            self._recover(db, now)
            job = db.execute("""SELECT * FROM n7_jobs WHERE scope=? AND state='queued'
                AND ready_at IS NOT NULL ORDER BY priority DESC,ready_at,rowid LIMIT 1""",
                (self.scope,)).fetchone()
            if not job:
                return None
            token = secrets.token_hex(24)
            db.execute("""UPDATE n7_jobs SET worker=?,token=?,deadline=?,state='running',
                          attempt=attempt+1 WHERE scope=? AND id=?""",
                       (worker, token, deadline, self.scope, job["id"]))
            self._event(db, now, job["id"], "claimed")
            spec = json.loads(job["spec"])
            return dict(id=job["id"], target=job["target"], attempt=job["attempt"] + 1,
                        token=token, lease_until=deadline, payload=spec["payload"],
                        deps=spec["deps"], previous=self._previous(db,job["id"]))

    def renew(self, token, lease_s=120):
        with self._tx() as (db, now):
            return bool(db.execute("""UPDATE n7_jobs SET deadline=max(deadline,?)
                WHERE scope=? AND token=? AND state='running' AND deadline>?""",
                (_deadline(now, lease_s), self.scope, token, now)).rowcount)

    def finish(self, token, ok, receipt, *, retry=False):
        if type(ok) is not bool or type(retry) is not bool or (ok and not receipt):
            raise ValueError("explicit boolean result and nonempty success evidence required")
        data = _json(receipt)
        with self._tx() as (db, now):
            job = db.execute("""SELECT * FROM n7_jobs WHERE scope=? AND token=?
                      AND state='running' AND deadline>?""", (self.scope, token, now)).fetchone()
            if not job:
                return False
            state = "passed" if ok else ("queued" if retry and job["attempt"] < job["budget"]
                                         else "failed")
            self._event(db, now, job["id"], "retry" if state == "queued" else state, data)
            self._release(db, now, job, state, data)
            if ok:
                key = self.scope, job["target"]
                others = db.execute("""SELECT id FROM n7_jobs WHERE scope=? AND target=?
                    AND state IN ('queued','running')""", key).fetchall()
                for other in others:
                    self._event(db, now, other["id"], "cancelled")
                    self._release(db, now, other, "cancelled")
                db.execute("""UPDATE n7_jobs AS j SET ready_at=? WHERE scope=?
                    AND state='queued' AND ready_at IS NULL AND id IN
                    (SELECT id FROM n7_deps WHERE scope=? AND parent=?) AND """ + _READY,
                    (now, self.scope, *key))
            return True

    def _previous(self, db, id):
        r = db.execute("""SELECT receipt FROM n7_events WHERE scope=? AND id=?
            AND event IN ('retry','failed') ORDER BY seq DESC LIMIT 1""",
            (self.scope,id)).fetchone()
        return json.loads(r["receipt"]) if r else None

    def previous(self, id):
        with closing(self._connect()) as db:
            return self._previous(db, id)

    def status(self, id):
        with closing(self._connect()) as db:
            r = db.execute("""SELECT id,target,state,attempt,receipt FROM n7_jobs
                WHERE scope=? AND id=?""", (self.scope,id)).fetchone()
            if r:
                return dict(dict(r),status=r["state"],
                            receipt=json.loads(r["receipt"]) if r["receipt"] else None)
            return None

    def winner(self, target):
        with closing(self._connect()) as db:
            row = db.execute("""SELECT id,target,attempt,receipt FROM n7_jobs
                 WHERE scope=? AND target=? AND state='passed'""",
                 (self.scope, target)).fetchone()
            if row:
                return dict(dict(row), receipt=json.loads(row["receipt"]))
            return None

    def events(self, after=0, limit=1000):
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT seq,ts,id,target,event,worker,attempt,receipt
                FROM n7_events WHERE scope=? AND seq>? ORDER BY seq LIMIT ?""",
                (self.scope, after, limit))
            return [dict(dict(r), receipt=json.loads(r["receipt"]) if r["receipt"] else None)
                    for r in rows]

    def stats(self):
        with closing(self._connect()) as db:
            counts = dict.fromkeys(("queued","running","passed","failed","cancelled"), 0)
            counts.update(ready=0, blocked=0, oldest_ready_s=0.0, expired=0)
            now = time.time()
            for state,n,ready,old,expired in db.execute("""SELECT state,count(*),
                    count(ready_at),min(ready_at),sum(deadline<=?) FROM n7_jobs
                    WHERE scope=? GROUP BY state""", (now,self.scope)):
                counts[state] = n
                if state == "queued":
                    counts.update(ready=ready, blocked=n-ready,
                                  oldest_ready_s=max(0.0, now-old) if ready else 0.0)
                if state == "running":
                    counts["expired"] = expired
            return counts
