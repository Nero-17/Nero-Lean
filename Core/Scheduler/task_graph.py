"""NeroLean 7. Pure planning over a reviewed, frozen task ledger."""
from collections import Counter, defaultdict
from hashlib import sha256
import heapq
import json
import math


def _name(v):
    if not isinstance(v, str) or not v.strip():
        raise ValueError("expected nonempty string")
    return v


def _names(v):
    if not isinstance(v, list) or len({_name(k) for k in v}) != len(v):
        raise ValueError("expected distinct names")
    return v


def _count(v):
    if type(v) is not int or v < 0:
        raise ValueError("expected nonnegative integer")
    return v


def _key(*parts):
    return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def plan(cfg):
    """No side effects. Caller enforces admission and atomically reserves claims."""
    if not isinstance(cfg.get("tasks"), list):
        raise ValueError("tasks must be a list")
    tasks = {}
    edges = defaultdict(list)
    degree = {}
    for raw in cfg["tasks"]:
        if not isinstance(raw, dict):
            raise ValueError("expected task object")
        t = dict(raw)
        k = _name(t.get("id"))
        if k in tasks:
            raise ValueError("duplicate: " + k)
        _name(t.get("statement"))
        degree[k] = len(_names(t.get("deps")))
        for d in t["deps"]:
            edges[d].append(k)
        _names(t.setdefault("routes", []))
        if t.get("owner") is not None:
            _name(t["owner"])
        _count(t.setdefault("attempt", 0))
        if t.setdefault("status", "pending") not in (
                "pending", "writing", "ready", "failed", "conditional", "passed", "merged"):
            raise ValueError("unknown status: " + k)
        s = t.setdefault("seconds", 1)
        if type(s) not in (int, float) or s < 0 or s > 1e15 or not math.isfinite(s):
            raise ValueError("invalid seconds")
        tasks[k] = t

    missing = edges.keys() - tasks.keys()
    if missing:
        raise ValueError("unknown dependencies: " + repr(sorted(missing)))
    queue = [k for k in tasks if not degree[k]]
    heapq.heapify(queue)
    order, closed, digest = [], {}, {}
    while queue:
        k = heapq.heappop(queue)
        order.append(k)
        t = tasks[k]
        complete = all(closed[d] for d in t["deps"])
        if t["status"] == "merged" and not complete:
            raise ValueError("merged with unresolved dependency: " + k)
        closed[k] = complete and t["status"] in ("passed", "merged")
        digest[k] = _key(cfg.get("revision", ""), k, t["statement"],
                         sorted((d, digest[d]) for d in t["deps"]))
        for child in edges[k]:
            degree[child] -= 1
            if not degree[child]:
                heapq.heappush(queue, child)
    if len(order) != len(tasks):
        raise ValueError("dependency cycle")

    rank = {}
    for k in reversed(order):
        rank[k] = (0 if tasks[k]["status"] == "merged" else tasks[k]["seconds"]) + max(
            (rank[c] for c in edges[k]), default=0)
    priority = sorted(order, key=lambda k: -rank[k])
    size = _count(cfg.get("team_size", 10))
    if not size:
        raise ValueError("team_size must be positive")
    claimed = set(_names(cfg.get("claimed", [])))
    proposed, held, checks, merges = [], {}, [], []
    for k in priority:
        t = tasks[k]
        status = t["status"]
        if status == "merged":
            continue
        if t.get("owner") or status == "writing":
            held[k] = "assigned" if t.get("owner") else "confirm_orphan"
            continue
        unresolved = [d for d in t["deps"] if not closed[d]]
        if status == "passed" and closed[k]:
            role = "merge"
            merges.append(k)
        elif status in ("passed", "conditional", "ready"):
            if unresolved and status != "ready":
                held[k] = "await_predecessors"
                continue
            role = "check"
            checks.append(k)
        else:
            role = "repair" if status == "failed" else "write"
        routes = t["routes"] if role in ("write", "repair") else []
        assumptions = [{"id": d, "statement": tasks[d]["statement"]} for d in unresolved]
        for lane, route in enumerate(routes or ["default"]):
            claim = _key(digest[k], role, route, t["attempt"], unresolved)
            if claim not in claimed:
                proposed.append((lane, dict(id=k, role=role, route=route, claim=claim,
                    statement=t["statement"], assumptions=assumptions, deps=t["deps"],
                    critical_seconds=rank[k])))

    slots = _count(cfg.get("agent_slots", len(proposed)))
    caps = {role: _count(cfg.get(role + "_slots", slots))
            for role in ("write", "repair", "check", "merge")}
    assignments, deferred, teams = [], [], {}
    staff = Counter()
    for _, item in sorted(proposed, key=lambda x: x[0]):
        role = item["role"]
        if len(assignments) >= slots or staff[role] >= caps[role]:
            deferred.append(item["claim"])
            continue
        group = f"{role}-{staff[role] // size + 1}"
        teams.setdefault(group, []).append(item["claim"])
        item["team"] = group
        staff[role] += 1
        assignments.append(item)
    return dict(order=order, assignments=assignments, teams=teams, staff=dict(staff),
                critical_seconds=max(rank.values(), default=0), held=held, deferred=deferred,
                merge_ready=merges, check_ready=checks)
