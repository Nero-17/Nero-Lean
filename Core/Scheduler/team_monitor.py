"""Private v13 monitor. Caller runs ticks inside the existing ledger transaction."""
from math import isfinite
from native_ledger import admitted, need, label, ready_dep

ROOT = "/root"


def _windows(s, now, start):
    # One first delivery per obligation across both windows and historical retries.
    cases = s.get("v11", {})
    stats = {name: {} for name in ("delivered", "passed", "returned")}
    def count(which, key, at):
        if at is not None and start <= at <= now:
            bucket = stats[which]
            bucket[key] = min(bucket.get(key, at), at)
    for key, task in s["tasks"].items():
        if task["state"] == "delivered" and task.get("evidence") and "ticket" not in task:
            count("delivered", key, task["at"])
    for key, c in list(cases.get("cases", {}).items()) + [(a["id"], a) for a in cases.get("archive", [])]:
        if c.get("sha256"):
            count("delivered", key, c.get("at"))
            if c["stage"] in ("review", "returned") and c.get("receipt"):
                count("passed", key, c.get("checked"))
                if c["stage"] == "returned":
                    count("returned", key, c.get("returned"))
    return {k: dict(previous=sum(now-600 < t <= now-300 for t in times.values()),
                    current=sum(now-300 < t <= now for t in times.values()),
                    latest=max(times.values(), default=None))
            for k, times in stats.items()}


def _manager(active, group):
    while group and group not in active:
        group = group.rpartition("/")[0]
    return group or ROOT


def _receipts(m, rows, active, now):
    for row in rows:
        ref = label(row["receipt"])
        if ref in m["receipts"]:
            need(m["receipts"][ref]["row"] == row, "conflicting monitor receipt")
            continue
        incident = m["open"].get(row["key"])
        need(incident and incident["owner"] == row["owner"], "stale incident owner")
        action = row["action"]
        need(action in ("ack", "reassign", "resolve"), "invalid incident response")
        if action == "reassign":
            need(row["to"] in active and row["to"] != incident["owner"], "inactive reassignment")
            incident.update(owner=row["to"], assigned=now, ack=None)
        elif action == "ack":
            incident.update(ack=now)
        else:
            del m["open"][row["key"]]
        m["receipts"][ref] = dict(row=dict(row), at=now, opened=incident["opened"])


def _number(row, name, upper=None):
    x = row.get(name)
    if x is not None:
        need((type(x) is int or (name == "cpu_percent" and type(x) is float and isfinite(x)))
             and x >= 0 and (upper is None or x <= upper), "invalid sample " + name)
    return x

def tick(s, cfg, report, now):
    """Root-verified sample. Caller also checks STOP/PAUSE, identity and scope."""
    if s.get("paused", True) or not admitted(cfg):
        return {"held": True}
    v = s["v12"]
    owner = cfg.get("supply_owner", ROOT)
    need(owner in v["active"], "unconfirmed supply owner")
    evidence = label(report.get("evidence"))
    m = s.setdefault("team_monitor", dict(open={}, receipts={}, since={}, history=[], samples=[]))
    last = m.get("last")
    need(last is None or now >= last, "monitor clock reversed")
    continuous = last is not None and now-last <= 60
    previous = m["since"] if continuous else {}
    timers = {}
    conditions = {}
    def track(kind, subject, delay, who, action, origin=None):
        key = kind + ":" + subject
        timers[key] = previous.get(key, now) if origin is None else origin
        if now-timers[key] >= delay:
            conditions[key] = (who, action)

    platform = _number(report, "platform_capacity")
    resources = _number(report, "resource_capacity")
    actual = _number(report, "actual_started")
    cpu = _number(report, "cpu_percent", 100)
    blocked = report.get("migration_blocked", [])
    need(isinstance(blocked, list) and all(label(k) for k in blocked), "invalid migration list")
    for k in set(blocked):
        track("migration", k, 300, ROOT, "review_independence_preserve_old_writer")
    ready, demand, pending = [], [], []
    graph_ready, missing, gaps = [], set(), {}
    isolated = set(s.get("v13_partition", {}).get("isolated", []))
    for key, card in v["cards"].items():
        if key in isolated:
            continue
        task = s["tasks"][key]
        if not ready_dep(s, key):
            pending.append(key)
        if task["state"] not in ("queued", "reserved", "running"):
            continue
        if not all(ready_dep(s, dep) for dep in task["spec"]["deps"]):
            continue
        demand.append(key)
        group = task["spec"]["group"]
        who = _manager(v["active"], group)
        if task["state"] == "queued":
            graph_ready.append(key)
            if group in v["active"]:
                ready.append(key)
                track("unassigned", key, 60, who, "check_parent_capacity_and_dispatch")
            else:
                # Only the first missing edge has a currently authorized parent.
                child = group
                while child not in v["active"]:
                    missing.add(child)
                    parent = v.get("managers", {}).get(child, child.rpartition("/")[0])
                    need(parent and child.startswith(parent + "/"), "invalid manager path")
                    if parent in v["active"]:
                        break
                    child = parent
                row = gaps.setdefault(parent, dict(parent=parent, blocked_tasks=0,
                    children=set(), awaiting=set()))
                row["blocked_tasks"] += 1
                row["awaiting" if child in v.get("pending", {}) else "children"].add(child)
        elif task["state"] == "reserved":
            worker = s["workers"].get(task.get("worker"), {})
            track("unstarted", key, 60, who, "reconcile_before_reassignment", worker.get("seen"))
    for path, record in v.get("pending", {}).items():
        track("manager", path, 60, record["parent"], "check_native_receipt", record["at"])
    for row in gaps.values():
        row.update(children=sorted(row["children"]), awaiting=sorted(row["awaiting"]),
                   missing_count=len(row["children"]))
        if row["children"]:
            track("expand_managers", row["parent"], 0, row["parent"],
                  "expand_missing_manager_paths_via_wave13")
    by_parent = sorted(gaps.values(), key=lambda r: (-r["missing_count"], -r["blocked_tasks"], r["parent"]))
    capacity = None if None in (platform, resources) else min(platform, resources, 2000)
    executable = min(capacity, len(demand)) if capacity is not None else None
    if executable and actual is not None and actual*5 < executable:
        track("low_start", "project", 300, ROOT, "inspect_supply_parent_and_capacity")
    if pending and cpu is not None and cpu < 60:
        track("low_cpu", "project", 180, ROOT, "inspect_supply_transfer_locks_and_failures")
    windows = _windows(s, now, v["since"])
    latest = windows["delivered"]["latest"]
    if pending:
        track("no_delivery", "project", 600, ROOT, "audit_blockers_and_delivery",
              max(v["since"], latest if latest is not None else v["since"]))
    reserve = sum(v["cards"][k]["seconds"] for k in ready)
    seconds = reserve / executable if executable else None
    graph_reserve = sum(v["cards"][k]["seconds"] for k in graph_ready)
    graph_seconds = graph_reserve / executable if executable else None
    if pending and (not graph_ready or (graph_seconds is not None and graph_seconds < 300)):
        track("low_supply", "project", 0, owner,
              "resolve_manager_paths_first" if gaps else "recheck_frozen_pool_then_request_reviewed_split")
    _receipts(m, report.get("acks", []), v["active"], now)
    for key in list(m["open"]):
        if key not in conditions:
            m["history"].append(dict(m["open"].pop(key), cleared=now, reason="condition_not_observed"))
    for key, (who, action) in conditions.items():
        incident = m["open"].setdefault(key, dict(key=key, opened=now, owner=who, assigned=now,
            ack=None, action=action, evidence=evidence, since=timers[key]))
        incident["action"] = action
        if key.startswith("expand_managers:"):
            incident.update(gaps[who])
        if incident["owner"] not in v["active"] or (incident["ack"] is None and
                now-incident["assigned"] >= 60 and incident["owner"] != ROOT):
            incident.update(escalated_from=incident["owner"], owner=ROOT, assigned=now, ack=None)
    m.update(last=now, since=timers)
    m["samples"] = [x for x in m["samples"] if x["at"] > now-600]
    m["samples"].append(dict(at=now, evidence=evidence, actual=actual, demand=executable, cpu=cpu))
    return dict(held=False, demand=len(demand), executable=executable, actual_started=actual,
        graph_ready=graph_ready, graph_ready_count=len(graph_ready), dispatchable_count=len(ready),
        missing_manager_paths=sorted(missing), management_blocked=len(graph_ready)-len(ready),
        manager_gaps=by_parent, largest_gap=by_parent[0] if by_parent else None,
        ready=ready, supply=dict(owner=owner, reserve_seconds=seconds, target_seconds=900,
        graph_reserve_seconds=graph_seconds,
        shortfall_worker_seconds=max(0, 900*executable-reserve) if executable else None),
        incidents=[dict(x) for x in m["open"].values()], windows=windows,
        full_windows=now-v["since"] >= 600, window_seconds=300)
