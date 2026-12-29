"""Conflict partitioning inside the original admitted ledger transaction."""
from collections import defaultdict
from copy import deepcopy
from graphlib import TopologicalSorter
import re
import handoff_api, org_ledger
from native_ledger import label, need, spec


def path(p):
    need(re.fullmatch(r"work/(?:[\w.-]+/)*[\w.-]+\.lean", label(p)) and not set(p.split("/")) & {".",".."}, "unknown output")
    return p.casefold()


def partitions(ledger, conflicts, *, scope_known, writer, expected_writer, cards=None, legacy_outputs=None):
    need(scope_known is True and ledger.get("paused") is False, "scope or pause")
    v = ledger["v11"]
    need(handoff_api.native(writer) == expected_writer == v["verifier"], "writer mismatch")
    label(v["host"])
    old = ledger["tasks"]
    live = ledger.get("v12", {}).get("cards", {})
    if cards is None:
        frozen = ledger.get("v13_frozen_isolated", {})
        need(not frozen.keys() & live.keys(), "active and isolated id overlap")
        cards = {**live, **frozen}
    need(isinstance(cards, dict) and cards, "missing reviewed cards")
    if legacy_outputs is None:
        legacy_outputs = {}
    need(isinstance(legacy_outputs, dict) and legacy_outputs.keys() <= old.keys(), "unknown legacy id")
    need(isinstance(conflicts,list) and all(label(k) and (k in old or k in cards) for k in conflicts), "unknown conflict scope")
    reasons, outputs, texts = defaultdict(set), defaultdict(set), defaultdict(set)
    graph = {}
    for k, card in cards.items():
        need(k == card["id"], "card mismatch")
        graph[k] = spec(card)["deps"]
        need(all(d in cards for d in graph[k]), "unknown dependency")
        outputs[path(card["output"])].add(k)
        texts[" ".join(card["task"].split())].add(k)
    for k in conflicts:
        reasons[k].add("explicit")
    for k, x in old.items():
        need(x["spec"]["id"] == k, "legacy key mismatch")
        ticket = x.get("ticket", {})
        case = v["cases"].get(k, {})
        paths = {path(p) for p in (ticket.get("output"), case.get("source"), legacy_outputs.get(k)) if p is not None}
        need(paths, "missing reviewed output for " + k)
        for p in paths:
            outputs[p].add(k)
        texts[" ".join(x["spec"]["task"].split())].add(k)
        if k not in cards:
            continue
        card = cards[k]
        if k not in live:
            reasons[k].add("legacy id")
        elif (spec(card) != x["spec"] or live[k] != card or any(ticket.get(f) != card[f] for f in org_ledger.FIELDS) or paths != {path(card["output"])}):
            reasons[k].add("frozen mismatch")
        if x["state"] == "blocked":
            reasons[k].add("blocked")
        if x["state"] == "delivered" and not case:
            reasons[k].add("unbound delivery")
    need(live.keys() <= old.keys() and live.keys() <= cards.keys(), "missing active card")
    for table, reason in ((outputs, "output collision"), (texts, "duplicate assignment")):
        for bucket in table.values():
            if len(bucket) > 1:
                for k in bucket:
                    if k in cards:
                        reasons[k].add(reason)
    claims = defaultdict(list)
    for name, worker in ledger["workers"].items():
        for k in worker["ids"]:
            need(k in old, "unknown lease scope")
            claims[k].append(name)
            if worker["state"] == "quarantine":
                reasons[k].add("quarantined lease")
    for k in live:
        x = old[k]
        if x["state"] not in ("queued","delivered","blocked","reserved","running"):
            reasons[k].add("unknown state")
        if claims[k] != ([x.get("worker")] if x["state"] in ("reserved","running") else []):
            reasons[k].add("lease mismatch")
    for k in TopologicalSorter(graph).static_order():
        for d in graph[k]:
            if reasons.get(d):
                reasons[k].add("dependency " + d)
    return dict(isolated=sorted(cards.keys() & reasons.keys()), retained=sorted(cards.keys() - reasons.keys()), historical=sorted(old.keys() - cards.keys()), reasons={k:sorted(r) for k,r in reasons.items() if r})


def install13(s, m, now):
    need("v12" not in s and "v13_partition" not in s, "use hot attach")
    tree = org_ledger.prepare(m)
    cards = {t["id"]: t for t in tree["tasks"]}
    result = partitions(s, m["conflicts"], scope_known=m["scope_known"], writer=m["verifier"], expected_writer=s["v11"]["verifier"], cards=cards, legacy_outputs=m.get("legacy_outputs"))
    need(not tree["managers"].keys() & s["workers"].keys() and m["verifier"] not in s["workers"], "role conflict")
    shell = {k:s[k] for k in ("project","owner","version")}
    shell.update(tasks={}, workers={})
    org_ledger.install(shell, m, now)
    draft = deepcopy(s)
    handoff_api.install(draft, dict(m, groups=tree["groups"]), now)
    v = draft["v12"] = shell["v12"]
    v["cards"] = {k:cards[k] for k in result["retained"]}
    draft["tasks"].update({k:shell["tasks"][k] for k in result["retained"]})
    draft["v13_legacy_outputs"] = dict(m.get("legacy_outputs", {}))
    draft["v13_partition"] = result
    draft["v13_frozen_isolated"] = {k:cards[k] for k in result["isolated"]}
    s.update(draft)
    return result

def repartition13(s, conflicts, *, scope_known, writer, expected_writer, now, legacy_outputs=None):
    """Recheck the full map. Only the outer root transaction can clear a prior hold."""
    saved = dict(s.get("v13_legacy_outputs", {}))
    if legacy_outputs is not None:
        need(isinstance(legacy_outputs, dict), "unknown output map")
        for k, p in legacy_outputs.items():
            need(path(saved.setdefault(k, p)) == path(p), "legacy output changed")
    result = partitions(s, conflicts, scope_known=scope_known, writer=writer,
                         expected_writer=expected_writer, legacy_outputs=saved)
    frozen = s.get("v13_frozen_isolated", {})
    restore = frozen.keys() & set(result["retained"])
    if restore:
        need(not restore.intersection(s["tasks"]) and
             not restore.intersection(s["v11"]["cases"]), "legacy evidence remains")
        # Validate the combined graph before publishing any row.
        from native_ledger import ingest
        draft = {"tasks":dict(s["tasks"])}
        ingest(draft, {"tasks":[frozen[k] for k in sorted(restore)]}, now)
        for k in restore:
            t = frozen[k]
            draft["tasks"][k].update(source=t["source"], splitter=t["group"],
                producer=t["group"], ticket={f:t[f] for f in org_ledger.FIELDS})
        s["tasks"] = draft["tasks"]
        for k in restore:
            s["v12"]["cards"][k] = frozen.pop(k)
    s["v13_legacy_outputs"] = saved
    s["v13_partition"] = result
    return result
