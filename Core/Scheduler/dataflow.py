"""Internal NeroLean 7. Compile frozen work into a queue DAG; never accept a paper."""
from copy import deepcopy
from hashlib import sha256
import json


def _key(*parts):
    return "flow7." + sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _require(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("flow7 requires a nonempty string")
    return value


def compile_jobs(cfg, plan):
    """Expand the whole graph. Capacity is applied by the consuming worker pool."""
    rev = _require(cfg["revision"])
    tasks = {_require(t["id"]): t for t in cfg["tasks"]}
    order = plan["order"]
    if (not tasks or len(tasks) != len(cfg["tasks"]) or len(order) != len(tasks)
            or set(order) != set(tasks)):
        raise ValueError("incomplete or duplicate task graph")
    jobs, merged = [], {}
    for n, name in enumerate(order):
        t = tasks[name]
        deps = t.get("deps", [])
        if not isinstance(deps, list) or len(set(deps)) != len(deps) or not set(deps) <= merged.keys():
            raise ValueError("missing, cyclic, duplicate or out of order dependency")
        if t.get("frozen", True) is not True:
            raise ValueError("unfrozen task")
        statement = _require(t["statement"])
        assumptions = [{"id": d, "statement": tasks[d]["statement"]} for d in deps]
        routes = t.get("routes") or ["default"]
        if not isinstance(routes, list) or len(set(routes)) != len(routes):
            raise ValueError("routes must be distinct")
        status = t.get("status", "pending")
        if status not in ("pending", "failed", "ready", "conditional", "passed", "merged"):
            raise ValueError("active or unknown task cannot be duplicated: " + name)
        if status in ("passed", "merged", "ready", "conditional"):
            _require(t.get("evidence"))
            routes = ["existing"]
        retries = t.get("repairs", cfg.get("repairs", 2))
        if type(retries) is not int or not 0 <= retries <= 8:
            raise ValueError("repairs must be an integer in [0,8]")
        priority = len(order) - n

        def add(stage, inputs, route=None, target=None):
            jid = _key(rev, name, stage, route)
            payload = dict(flow7=True, stage=stage, task=name, route=route,
                           revision=rev, statement=statement, assumptions=assumptions,
                           inputs=inputs, evidence=t.get("evidence"),
                           context=t.get("context", {}))
            jobs.append(dict(id=jid, target=target or jid, payload=deepcopy(payload),
                             deps=list(inputs), priority=priority,
                             max_attempts=1 + retries if stage == "check" else 1))
            return target or jid

        verified = _key(rev, name, "verified")
        for route in routes:
            _require(route)
            source = add("load" if status in ("passed","merged","ready","conditional") else "write",
                         [], route)
            add("check", [source], route, verified)
        merged[name] = add("merge", [verified] + [merged[d] for d in deps])
        add("replay", [merged[name]])
    return jobs


def run_stages(job, invoke, winners, previous=None):
    """Run one leased job. invoke isolates each operation and checks its receipts."""
    p = deepcopy(job["payload"])
    stage = p["stage"]
    rev = p["revision"]
    if p.get("flow7") is not True or stage not in ("load", "write", "check", "merge", "replay"):
        raise ValueError("unknown flow stage")
    if sorted(job["deps"]) != sorted(p["inputs"]):
        raise ValueError("dependency mismatch")

    def valid(receipt, jid):
        return (isinstance(receipt, dict) and receipt.get("ok") is True
                and receipt.get("id") == jid and receipt.get("revision") == rev
                and isinstance(receipt.get("evidence"), str) and receipt["evidence"].strip())

    p["winners"] = {}
    for dep in p["inputs"]:
        w = winners.get(dep)
        if not w or w.get("target") != dep or not valid(w.get("receipt"), w["id"]):
            raise ValueError("invalid upstream receipt")
        p["winners"][dep] = deepcopy(w)

    def call(action):
        result = invoke(action, deepcopy(dict(p, stage=action)))
        if valid(result, job["id"]):
            return dict(result)
        return dict(result if isinstance(result, dict) else {}, ok=False,
                    id=job["id"], revision=rev, failed_stage=action)

    prior = previous if previous is not None else job.get("previous")
    if stage == "check" and job["attempt"] > 1 and prior is not None:
        if not isinstance(prior, dict) or prior.get("ok") is not False:
            raise ValueError("expected a failed attempt")
        p["previous"] = deepcopy(prior)
        fixed = call("repair")
        if fixed["ok"] is not True:
            return fixed
        p["repair"] = fixed
        result = call("check")
        result["trace"] = [fixed]
        return result
    return call(stage)
