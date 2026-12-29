"""Read-only scheduling estimates for the native ledger. Eligibility stays with native_ledger."""
from graphlib import TopologicalSorter
from heapq import nlargest


def _metrics(s):
    tasks = s["tasks"]
    cards = s["v12"]["cards"]
    cases = s.get("v11", {}).get("cases", {})
    failures = s["v12"].get("failures", {})
    active = {k for k in cards if cases.get(k, {}).get("stage") != "returned"}
    downstream = {k: [] for k in active}
    unlocks = dict.fromkeys(active, 0)
    pending = {}
    for k in active:
        deps = set(tasks[k]["spec"].get("deps", ()))
        if any(d not in tasks for d in deps):
            raise ValueError(f"unknown predecessor of {k}")
        # Historic rows outside the card set have no remaining scheduled work.
        pending[k] = deps & active
        for d in pending[k]:
            downstream[d].append(k)
            if len(pending[k]) == 1:
                unlocks[d] += 1

    result = {}
    # Reversing the dependency graph visits sinks first, even on very long chains.
    for k in TopologicalSorter(downstream).static_order():
        children = downstream[k]
        seconds = cards[k]["seconds"]
        if type(seconds) is not int or seconds <= 0:
            raise ValueError(f"invalid seconds for {k}")
        path = seconds + max((result[d]["path_seconds"] for d in children), default=0)
        repair = cases.get(k, {}).get("stage") == "repair"
        count = max(int(repair), failures.get(k, 0))
        # Mixed radix keeps one second of critical path ahead of all tie-breaks.
        # Cap retry influence to prevent a single runaway failure dominating ties.
        score = (path * 11 + min(count, 10)) * (len(active) + 1) + unlocks[k]
        result[k] = dict(id=k, group=cards[k].get("group"), score=score,
                         path_seconds=path, seconds=seconds, failures=count,
                         unlocks=unlocks[k], dependents=len(children),
                         pending=len(pending[k]), state=tasks[k]["state"],
                         repair=repair)
    return result


def rank(s):
    """Return positive scores, highest first in preference. Keep priority for ties."""
    return {k: row["score"] for k, row in _metrics(s).items()}


def bottlenecks(s):
    """Recommend review of existing work only. Never change assignments or leases."""
    def candidates():
        for row in _metrics(s).values():
            if row["repair"] or row["failures"]:
                action = "增援复核首错，核对修复记录"
            elif row["state"] == "blocked" or row["pending"]:
                action = "核对前驱及阻塞原因，增援未完成前驱"
            elif row["dependents"]:
                action = "评估拆分关键路径，增援当前负责人"
            else:
                continue
            yield dict(row, action=action)

    return nlargest(10, candidates(), key=lambda x: (
        x["score"], s["tasks"][x["id"]]["spec"].get("priority", 0), x["id"]))
