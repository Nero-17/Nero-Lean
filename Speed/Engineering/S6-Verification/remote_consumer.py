"""Private GCE queue consumer. One trusted V8 publisher, isolated V7 root."""
import concurrent.futures as futures
import json
import math
import os
from pathlib import Path
import socket
import sys
import time


def guard(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def host(c):
    guard(sys.platform == "linux" and
          Path("/sys/class/dmi/id/product_name").read_text().strip() == "Google Compute Engine"
          and socket.gethostname().split(".")[0] == c["host"], "wrong GCE guest")


def ticks():
    return list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))


def observe(paths, seconds=1):
    start = time.monotonic()
    a = ticks()
    time.sleep(seconds)
    delta = [y-x for x,y in zip(a,ticks())]
    total = sum(delta)
    guard(total > 0 and min(delta) >= 0, "invalid CPU sample")
    mem = {k.rstrip(":"): int(v)*1024 for k,v,*_ in
           (line.split() for line in Path("/proc/meminfo").read_text().splitlines())}
    disks = {}
    for path in paths:
        guard(Path(path).is_absolute(), "absolute storage paths required")
        stat = os.statvfs(path)
        guard(stat.f_blocks > 0 and stat.f_files > 0, "unknown capacity")
        disks[str(path)] = dict(free_bytes=stat.f_bavail*stat.f_frsize,
            free_inodes=stat.f_favail, used=1-stat.f_bavail/stat.f_blocks,
            inode_used=1-stat.f_favail/stat.f_files)
    return dict(time=time.time(), sample_s=time.monotonic()-start,
        cpu=1-(delta[3]+delta[4])/total, iowait=delta[4]/total,
        cpus=len(os.sched_getaffinity(0)), available=mem["MemAvailable"],
        total=mem["MemTotal"], disks=disks)


def allowance(m, c, limit, active):
    threads, gib = c["threads_per_job"], c["memory_gib_per_job"]
    guard(type(threads) is int and threads > 0 and type(gib) in (int,float)
          and math.isfinite(gib) and gib > 0, "invalid job estimates")
    pressure = max(max(d["used"],d["inode_used"]) for d in m["disks"].values())
    if pressure >= .90 or m["available"] <= .10*m["total"] or m["cpu"] >= .95:
        return 0
    memory = int((m["available"]-.15*m["total"])/(gib*2**30))
    cpu = math.ceil((.90-m["cpu"])*m["cpus"]/threads)
    return max(0,min(limit-active, memory, cpu, max(1,m["cpus"]//threads)-active))


def approved(c):
    guard(c.get("approved_queue") is True and c.get("exclusive_queue") is True
          and not c.get("project_builder"), "exclusive reviewed queue required")


def run(review, decide, *, observe_only=False, once=False):
    import queue_service
    import queue_publisher
    review = Path(review).resolve()
    s = json.loads(review.read_bytes())
    c = s["v9gce"]
    host(c)
    paths = ["/", str(Path.cwd()), s["v7"]["root"], *c["mounts"]]
    if observe_only:
        return observe(paths)
    def admitted(current):
        guard(current == s, "review changed")
        approved(c)
        return queue_service.validate(current, decide(current))
    admitted(s)
    import fcntl
    service = queue_service.Service(review, admitted)
    q = service.queue
    limit = service.cfg.get("max_workers",8)
    active = set()
    with (service.root/"service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        service.check()
        old = q.stats()
        if old["running"]:
            guard(old["expired"] == old["running"] and
                  c.get("reconciled_service") == (service.root/"n9-owner").read_text().strip()
                  and c.get("reconciliation_evidence"), "verify prior processes and receipts first")
            q.recover()
        (service.root/"n9-owner").write_text(service.name)
        with futures.ThreadPoolExecutor(limit) as pool:
            while not service.stop.is_set():
                service.check()
                m = observe(paths)
                for f in list(active):
                    if f.done():
                        f.result()
                        active.remove(f)
                stats = q.stats()
                guard(not stats["expired"] and stats["running"] <= len(active),
                      "reconcile lost or foreign leases")
                slots = allowance(m,c,limit,len(active))
                service.check()
                if slots:
                    queue_publisher.inbox(service)
                launched = 0
                for _ in range(slots):
                    service.check()
                    job = q.claim(service.name,lease_s=service.lease)
                    if not job:
                        break
                    active.add(pool.submit(service.execute,job))
                    launched += 1
                report = dict(metrics=m, queue=q.stats(), allowed=slots, launched=launched,
                              owner=service.name)
                queue_service.atomic(service.root/"monitor9.json",report)
                if once:
                    for f in active:
                        f.result()
                    report["queue"] = q.stats()
                    return report
    return q.stats()
