"""Internal, private, per-review GCE queue service. No network listener."""
import concurrent.futures as futures
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from cluster import require, read
import task_graph
import queue_store
import queue_watch
import storage_check

def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def atomic(path, obj):
    tmp = path.with_name("." + uuid.uuid4().hex)
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")
    os.replace(tmp, path)

def options(cli, group):
    for name in ("serve7", "drain7", "pipe7", "status7", "plan7", "launch7"):
        group.add_argument("--" + name, action="store_true")
    group.add_argument("--submit7", type=Path)
    group.add_argument("--receipt7")

def validate(s, decision):
    require(decision["action"] == "ready" and s.get("trial") == "Y", "V7 admission or downstream trial missing")
    cfg = s["v7"]
    require(s.get("approved_gce_sandbox") is True and cfg.get("approved_adapter") is True, "sandbox or adapter not reviewed")
    for k in ("revision", "scope", "environment", "acceptance"):
        require(s.get(k), "missing " + k)
    require(cfg.get("project") and cfg["revision"] == s["revision"], "project/revision mismatch")
    for key, path in (("adapter_sha256", cfg["adapter"]), ("trial_sha256", s["trial_log"])):
        p = Path(path)
        require(p.is_absolute() and p.is_file() and p.stat().st_size and digest(p) == cfg[key], "invalid " + key)
    require(Path(cfg["root"]).is_absolute(), "absolute private root required")
    require(1 <= cfg.get("max_workers", 8) <= 512 and 1 <= cfg.get("timeout_s",300) <= 86400, "invalid limits")
    return cfg

class Service:
    def __init__(self, review, admitted):
        self.review = Path(review).resolve()
        self.pin = digest(self.review)
        self.admitted = admitted
        self.cfg = c = admitted(read(self.review))
        self.root = Path(c["root"])
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(not self.root.is_symlink() and self.root.stat().st_uid == os.getuid() and
                not self.root.stat().st_mode & 0o022, "private owned queue directory required")
        self.db = self.root / "jobs.sqlite"
        self.queue = queue_store.Queue(self.db, c["project"], c["revision"])
        self.stop = threading.Event()
        self.lease = 90
        self.name = uuid.uuid4().hex
        self.events = self.root / "monitor.jsonl"
        self.last = time.monotonic()

    def check(self):
        require(digest(self.review) == self.pin, "review changed, reload required")
        self.admitted(read(self.review))
        require(not (self.root / "PAUSE").exists(), "queue paused")

    def request(self, cmd):
        q = self.queue
        if "receipt" in cmd:
            return q.status(cmd["receipt"])
        if "status" in cmd:
            return q.stats()
        self.check()
        jobs = cmd["submit"]
        require(isinstance(jobs, list) and all(isinstance(j["payload"], dict) for j in jobs), "expected job list")
        return {"submitted": q.submit_many(jobs)}

    def execute(self, job):
        q, c = self.queue, self.cfg
        token = job["token"]
        key = job["id"]
        payload = job["payload"]
        finished = threading.Event()
        lost = threading.Event()
        def renew():
            while not finished.wait(self.lease / 3):
                try:
                    if q.renew(token, lease_s=self.lease):
                        continue
                except Exception:
                    pass
                lost.set()
                break
        def invoke(stage, data):
            self.check()
            require(not lost.is_set(), "lost lease")
            wd = Path(tempfile.mkdtemp(prefix="attempt-", dir=self.root))
            req = dict(id=key, target=job["target"], attempt=job["attempt"], stage=stage,
                       project=c["project"], revision=c["revision"], payload=data, workdir=str(wd))
            t = time.monotonic()
            with (wd/"stdout").open("wb") as out, (wd/"stderr").open("wb") as err:
                proc = subprocess.Popen([sys.executable, "-B", c["adapter"]], cwd=wd,
                        stdin=subprocess.PIPE, stdout=out, stderr=err, start_new_session=True)
                try:
                    proc.communicate(json.dumps(req).encode(), timeout=c.get("timeout_s",300))
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                    return dict(ok=False, error="timeout", workdir=str(wd))
            try:
                r = json.loads((wd/"stdout").read_bytes())
                require(isinstance(r,dict) and type(r.get("ok")) is bool and r.get("id")==key
                    and r.get("revision")==c["revision"] and isinstance(r.get("evidence"),str)
                    and r["evidence"].strip(), "invalid adapter receipt")
                r["ok"] = r["ok"] and proc.returncode == 0
            except Exception as e:
                r = dict(ok=False, error=str(e))
            r.update(workdir=str(wd), exit_code=proc.returncode, wall_s=time.monotonic()-t,
                     full_acceptance_required=True)
            atomic(wd/"receipt.json",r)
            return r
        threading.Thread(target=renew, daemon=True).start()
        try:
            if payload.get("flow7") is True:
                import dataflow
                r = dataflow.run_stages(job,invoke,{d:q.winner(d) for d in job["deps"]},job.get("previous"))
            else:
                r = invoke(payload.get("stage","check"), payload)
            self.check()
            ok = r.get("ok") is True and not lost.is_set()
            retry = not ok and payload.get("stage","check")=="check" and (payload.get("flow7") or r.get("retry") is True)
            return q.finish(token,ok,r,retry=bool(retry))
        except Exception as exc:
            return q.finish(token,False,dict(ok=False,error=str(exc)))
        finally:
            finished.set()

    def serve(self, drain=False):
        import fcntl
        c,q = self.cfg,self.queue
        limit = c.get("max_workers",8)
        workers = min(limit,c.get("initial_workers",limit))
        from supply_plan import Supply
        supply = Supply(self.root,c)
        interval = min(55,max(1,c.get("sample_s",15)))
        active = set()
        last_sample = 0
        storage_state = None
        storage_check = 0
        inbox_check = 0
        with (self.root/"service.lock").open("a") as lock, futures.ThreadPoolExecutor(limit) as pool:
            fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            q.recover()
            while not self.stop.is_set():
                self.check()
                for f in list(active):
                    if f.done():
                        f.result()
                        active.remove(f)
                        self.last = time.monotonic()
                now = time.monotonic()
                if now >= storage_check:
                    storage = storage_check.check([self.root, Path.cwd()])
                    if storage["state"] != storage_state:
                        import sys
                        print(json.dumps({"storage": storage}), file=sys.stderr, flush=True)
                        last_sample = float("-inf")
                        storage_state = storage["state"]
                    storage_check = now + (1 if storage_state == "blocked" else .5)
                if storage_state == "blocked":
                    self.stop.wait(.5)
                    continue
                # Wake on a burst instead of leaving a new batch on one worker.
                if not drain and now >= inbox_check:
                    import queue_publisher
                    queue_publisher.inbox(self)
                    inbox_check = now + 1
                burst = (workers < limit and now-last_sample >= .5 and
                         q.stats()["ready"] > max(0,workers-len(active)))
                if now-last_sample >= interval or burst:
                    stats = q.stats()
                    m = dict(supply.measure(), workers=workers, queued=stats["ready"],
                        running=stats["running"],oldest_s=stats["oldest_ready_s"] or 0,
                        stalled_s=now-self.last if stats["ready"] or active else 0,
                        failures=c.get("failures",0),writers=c.get("writers",0),
                        ready_to_write=c.get("ready_to_write",0))
                    d = supply.update(m,stats)
                    workers = min(limit,max(0,d["workers"]))
                    report = dict(time=time.time(),metrics=m,queue=stats,decision=d,storage=storage)
                    atomic(self.root/"monitor.json",report)
                    with self.events.open("a",encoding="utf8") as out:
                        print(json.dumps(report),file=out)
                    last_sample = now
                while len(active)<workers and not self.stop.is_set():
                    j = q.claim(self.name,lease_s=self.lease)
                    if not j:
                        break
                    active.add(pool.submit(self.execute,j))
                if drain and not active and not q.stats()["running"] and not q.stats()["ready"]:
                    break
                if active:
                    futures.wait(active, timeout=.15, return_when=futures.FIRST_COMPLETED)
                else:
                    self.stop.wait(.15)
        return q.stats()
