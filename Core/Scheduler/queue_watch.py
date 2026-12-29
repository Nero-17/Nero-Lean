"""Private NeroLean 7 telemetry, scheduling policy and matched comparisons."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import time


def _num(x, key, low=0, high=math.inf, integer=False):
    if (type(x) not in ((int,) if integer else (int, float))
            or not math.isfinite(x) or not low <= x <= high):
        raise ValueError(f"invalid {key}")
    return x


def _cpu():
    with open("/proc/stat", encoding="ascii") as f:
        line = f.readline().split()
    if line[0] != "cpu" or len(line) < 9:
        raise ValueError("missing Linux CPU counters")
    # guest and guest_nice are already part of user and nice
    c = list(map(int, line[1:9]))
    return sum(c), c[3], c[4], c[7]


def sample(interval=0.2):
    """Linux host CPU time, not load average. Keep steal and IO wait separate."""
    _num(interval, "interval", 0.01, 3600)
    start = time.monotonic()
    before = _cpu()
    time.sleep(interval)
    total, idle, wait, steal = (a-b for a, b in zip(_cpu(), before))
    if total <= 0 or min(idle, wait, steal, total-idle-wait-steal) < 0:
        raise ValueError("CPU counter discontinuity")
    mem = {}
    for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        key, value = line.split(":", 1)
        if key in ("MemAvailable", "MemTotal"):
            mem[key] = int(value.split()[0]) / 2**20
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    available = mem["MemAvailable"]
    cg = Path("/sys/fs/cgroup")
    try:
        quota, period = (cg/"cpu.max").read_text().split()
        if quota != "max":
            cores = min(cores, max(1, int(quota)//int(period)))
    except FileNotFoundError:
        pass
    try:
        limit = (cg/"memory.max").read_text().strip()
        if limit != "max":
            available = min(available, max(0, int(limit)-int((cg/"memory.current").read_text()))/2**30)
    except FileNotFoundError:
        pass
    return dict(ts=time.time(), interval_s=time.monotonic()-start, cores=cores,
                cpu_pct=100*(total-idle-wait-steal)/total,
                iowait_pct=100*wait/total, steal_pct=100*steal/total,
                mem_available_gib=available, mem_total_gib=mem["MemTotal"])


def decide(metrics, cfg):
    """Return desired parallelism, never kill active workers or launch commands."""
    m = metrics
    def count(k, default=0):
        return _num(m.get(k, default), k, integer=True)
    def config(k, default, low=0, integer=False):
        return _num(cfg.get(k, default), k, low, integer=integer)
    cores = _num(m["cores"], "cores", 1, integer=True)
    cpu = _num(m["cpu_pct"], "cpu_pct", 0, 100)
    mem = _num(m["mem_available_gib"], "mem_available_gib")
    wait = _num(m.get("iowait_pct", 0), "iowait_pct", 0, 100)
    steal = _num(m.get("steal_pct", 0), "steal_pct", 0, 100)
    workers, running, queued = count("workers", 1), count("running"), count("queued")
    writers, ready = count("writers"), count("ready_to_write")
    stale = count("expired_leases")
    actions, alerts = [], []
    threads = config("threads_per_worker", 1, 1, True)
    limit = min(config("max_workers", cores, 1, True), max(1, cores//threads))
    floor = min(config("min_workers", 1, 0, True), limit)
    reserve = config("reserve_gib", 2)
    per_worker = config("gib_per_worker", 4, 0.01)
    capacity = running + int(max(0, mem-reserve)//per_worker)
    target = _num(cfg.get("target_cpu_pct", 88), "target_cpu_pct", 1, 100)
    desired = workers
    if mem < reserve or (queued and capacity <= running):
        desired = 0 if mem < reserve else running
        alerts.append("memory_pressure")
        actions.append("defer_new_checks")
    elif wait >= 15 or steal >= 10 or cpu > min(98, target+7):
        desired = max(floor, math.floor(0.8*workers))
        alerts.append("io_pressure" if wait >= 15 else "host_pressure")
    elif queued and cpu < target-3:
        extra = max(1, math.floor(cores*(target-cpu)/(100*threads)))
        desired = max(workers, running + min(queued, extra))
    elif not queued and not running:
        desired = floor
    desired = min(limit, capacity, max(floor, desired)) if not alerts else min(limit, capacity, desired)
    if desired > workers:
        actions.append("expand_checks")
    if not queued and cpu < 30:
        actions.append("dispatch_ready" if ready else "inspect_upstream")
    if queued and _num(m.get("oldest_s", 0), "oldest_s") >= config("queue_alert_s", 60):
        alerts.append("queue_delay")
        actions.append("inspect_queue_and_locks")
    if stale:
        alerts.append("lease_expired")
        actions.append("reconcile_receipts_before_reassign")
    if count("failures") >= config("repair_after", 3, 1, True):
        actions.append("switch_route_or_reassign")
    if _num(m.get("stalled_s", 0), "stalled_s") >= config("stall_s", 900, 1):
        alerts.append("critical_path_stall")
        actions.append("race_frozen_routes")
    hires = min(ready, max(0, config("max_writers", writers+ready, 0, True)-writers))
    if hires and "dispatch_ready" not in actions:
        actions.append("dispatch_ready")
    if cfg.get("paused") or cfg.get("admitted") is False:
        return dict(workers=0, writers=writers, hire=0, actions=["drain"], alerts=alerts)
    return dict(workers=desired, writers=writers+hires, hire=hires, actions=actions, alerts=alerts)


def compare(baseline, candidate):
    """Compare paired, completed, resource-matched observations only."""
    for key in ("input_sha256", "acceptance_sha256", "environment_sha256",
                "resources", "scope", "cache", "kind"):
        value = baseline.get(key)
        if not value or value != candidate.get(key):
            raise ValueError(f"missing or mismatched {key}")
        if key.endswith("_sha256") and not re.fullmatch("[0-9a-f]{64}", str(value)):
            raise ValueError(f"invalid {key}")
    if baseline["kind"] not in ("synthetic", "live"):
        raise ValueError("kind must be live or synthetic")
    if baseline["scope"] not in ("probe", "batch", "full"):
        raise ValueError("invalid scope")
    for row in (baseline, candidate):
        if row.get("accepted") is not True or row.get("all_costs_included") is not True:
            raise ValueError("incomplete acceptance or incomplete costs")
        if not row.get("receipt"):
            raise ValueError("missing receipt")
        _num(row["wall_s"], "wall_s", 1e-9)
    if baseline["receipt"] == candidate["receipt"]:
        raise ValueError("same receipt")
    out = dict(scope=baseline["scope"], kind=baseline["kind"],
               speedup=baseline["wall_s"]/candidate["wall_s"])
    for key in ("wall_s", "model_tokens", "model_calls", "check_s", "queue_s"):
        a, b = baseline.get(key), candidate.get(key)
        for value in (a, b):
            if value is not None:
                _num(value, key, integer=key in ("model_tokens", "model_calls"))
        out[key+"_saved_pct"] = 100*(1-b/a) if a and b is not None else None
    return out


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="mode", required=True)
    sub.add_parser("sample").add_argument("--interval", type=float, default=1)
    for cmd, fields in (("decide", ("metrics", "cfg")), ("compare", ("baseline", "candidate"))):
        parser = sub.add_parser(cmd)
        for f in fields:
            parser.add_argument(f, type=Path)
    args = p.parse_args()
    def load(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))
    try:
        if args.mode == "sample":
            result = sample(args.interval)
        elif args.mode == "decide":
            result = decide(load(args.metrics), load(args.cfg))
        else:
            result = compare(load(args.baseline), load(args.candidate))
        print(json.dumps(result, allow_nan=False))
    except (KeyError, OSError, TypeError, ValueError, OverflowError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
