"""Native-only fanout inside the original ledger transaction."""
from collections import defaultdict
from math import isfinite
import uuid
import org_ledger
import parallel_team
from native_ledger import need,label,digest,ready_dep,free_slots,replenish,available


def occupied(s):
    v=s["v12"]
    paths=set(v["active"])|set(v["pending"])|set(v["roster"])|{s["v11"]["verifier"]}
    paths.update(w for w,x in s["workers"].items() if x["ids"] or x.get("enrolled"))
    paths.update(a["worker"] for a in s["v11"].get("parallel",{}).get("leases",{}).values())
    return len(paths-{org_ledger.ROOT})


def check_capacity(s,e):
    for k in ("native_capacity","resource_capacity","other_slots"):
        need(type(e.get(k)) is int and e[k]>=0,"missing capacity or external occupancy")
    room=min(2000,e["native_capacity"],e["resource_capacity"])-e["other_slots"]-occupied(s)
    need(room>=0,"tree over capacity")
    return room


def preview(s):
    v=s["v12"]
    blocked=set(s.get("v13_partition",{}).get("isolated",[]))
    rows=[s["tasks"][k] for k in v["cards"] if k not in blocked and
          s["tasks"][k]["state"]=="queued" and
          all(ready_dep(s,d) for d in s["tasks"][k]["spec"]["deps"])]
    rows.sort(key=org_ledger.order(s))
    paths=defaultdict(list)
    seen=set()
    review=[]
    trial=s.get("v13",{}).get("borrow",{})
    if trial.get("lease"):
        k=trial["trial"]["id"]
        if k not in blocked and s["tasks"][k]["state"] in ("reserved","running","delivered") and trial["trial"]["review_group"] not in v["active"]:
            review.append(k)
    for x in [s["tasks"][k] for k in review]+rows:
        child=x["spec"]["group"]
        while child!=org_ledger.ROOT and child not in seen:
            seen.add(child)
            parent=v["managers"][child]
            if child not in v["active"] and child not in v["pending"]:
                paths[parent].append(child)
            child=parent
    return dict(review_only=review,ready=[x["spec"]["id"] for x in rows],managers=dict(paths),
                occupied=occupied(s),preparation_only=True)


def gate(s,e):
    actor=org_ledger.scope(s,e)
    org_ledger.verified(e)
    need(not s["paused"] and actor in s["v12"]["active"] and
         s["v12"]["active"][actor]==label(e.get("actor_id")) and
         e.get("stable") is True and e.get("lifecycle_checked") is True and
         label(e.get("pilot_receipt")) and label(e.get("environment")),"unverified pilot or parent")
    return actor,check_capacity(s,e)


def scale(s,e,now):
    actor,room=gate(s,e)
    need(actor==org_ledger.ROOT,"original owner required")
    a,b=e["before"],e["after"]
    v=s.setdefault("v13",{})
    for window in (a,b):
        need(window.get("environment")==e["environment"] and window.get("metric")=="returned" and
             all(type(window.get(k)) in (int,float) and isfinite(window[k]) for k in ("seconds","start")) and
             window["seconds"]>0 and window["start"]>=0,"use comparable timed windows")
        end=window["start"]+window["seconds"]
        actual={k for k,c in s["v11"]["cases"].items() if c["stage"]=="returned" and c.get("receipt")
                and window["start"]<=c["returned"]<end}
        ids=window.get("receipts")
        need(isinstance(ids,list) and len(ids)==len(actual) and set(ids)==actual,
             "window must match every verified returned card")
    need(a["seconds"]==b["seconds"] and a["start"]+a["seconds"]<=b["start"] and
         b["start"]>=v.get("scaled_at",0) and b["start"]+b["seconds"]<=now and
         len(b["receipts"])>len(a["receipts"]),"no new equal-window gain")
    key=digest(sorted(b["receipts"]))
    need(key not in s["used"] and digest(b) not in s["used"],"replayed growth evidence")
    cap=e["limit"]
    old=len(s.get("transferred",{}))
    busy=sum(bool(x["ids"]) for x in s["workers"].values())
    idle=sum(x["state"]=="idle" and x.get("enrolled") is True for x in s["workers"].values())
    need(type(cap) is int and s["limit"]+old<cap<=busy+min(len(preview(s)["ready"]),room+idle),
         "insufficient current work or tree capacity")
    s["limit"]=cap-old
    s["used"].extend([key,digest(b)])
    v.update(scaled_at=now,environment=e["environment"])
    return dict(limit=cap)


def reserve(s,e,now):
    actor,room=gate(s,e)
    v=s["v12"]
    batch=label(e["batch"])
    need(batch not in v["waves"],"inspect previous wave before retry")
    v["waves"][batch]=now
    out=defaultdict(list)
    replenish(s,now,heads_only=True)
    p=parallel_team.track(s,now)
    plan=preview(s)
    ready=set(plan["ready"])
    slots=free_slots(s)
    review_budget=0
    for key in plan["review_only"]:
        path=s["tasks"][key]["spec"]["group"]
        while path not in v["active"]:
            if path not in v["pending"]:review_budget+=1
            path=v["managers"][path]
    for x in available(s):
        if min(room-review_budget,slots)<=0:break
        g=x["spec"]["group"]
        k=x["spec"]["id"]
        if actor not in (org_ledger.ROOT,g) or k not in ready:continue
        w=g+"/solver_"+uuid.uuid4().hex[:12]
        need(w not in s["workers"] and w!=s["v11"]["verifier"] and w not in v["managers"],"path collision")
        lease=uuid.uuid4().hex
        x.update(state="reserved",worker=w)
        s["workers"][w]=dict(ids=[k],group=g,lease=lease,state="offered",seen=now)
        p["leases"][lease]=dict(worker=w,parent=g,op="spawn",head=k,at=now,phase="reserved")
        slots-=1
        room-=1
    for parent,items in parallel_team.assignments(s,now,None if actor==org_ledger.ROOT else actor).items():
        for item in items:
            entry=p["leases"][item["lease"]]
            if entry.get("wave12") or entry["phase"]!="reserved":continue
            if entry["head"] in s.get("v13_partition",{}).get("isolated",[]):continue
            entry["wave12"]=batch
            out[parent].append(dict(item,role="worker"))
    # Forecast unfinished paths separately from actual reservations. Only
    # unused registered leaves can offset the cost of a first worker.
    room-=review_budget
    pending=set(v["pending"])
    busy={a["worker"] for a in p["leases"].values()}
    idle=[w for w,x in s["workers"].items() if x["state"]=="idle" and
          x.get("enrolled") is True and not x["ids"] and w in v["roster"] and
          w not in busy and parallel_team.parent(w) in v["active"] and
          parallel_team.parent(w) in v["pool_scope"] and w not in v["managers"]
          and w!=s["v11"]["verifier"]]
    held={r.get("reuse_leaf") for r in v["pending"].values()}
    reusable=[w for w in idle if w not in held]
    credits=max(0,slots-len(held.intersection(idle)))
    report=dict(room_before_paths=room,pending_before=len(pending),
                free_production_slots=slots,qualified_idle=len(idle),
                pending_reuse=len(held.intersection(idle)),planned=[],deferred=[])
    considered=set()
    for k in plan["review_only"]+plan["ready"]:
        group=s["tasks"][k]["spec"]["group"]
        if group in v["active"] or group in considered:continue
        considered.add(group)
        g=group
        missing=[]
        while g not in v["active"]:
            missing.append(g)
            g=v["managers"][g]
        child=missing[-1]
        if actor not in (org_ledger.ROOT,g):
            report["deferred"].append(dict(group=group,reason="other_parent",parent=g))
            continue
        if child in pending:
            report["deferred"].append(dict(group=group,reason="pending_parent",child=child))
            continue
        review_only=k in plan["review_only"]
        reuse=not review_only and bool(credits and reusable and group in v["pool_scope"])
        cost=len(missing)+int(not reuse and not review_only)
        if review_only:room+=review_budget
        if cost>room:
            report["deferred"].append(dict(group=group,reason="insufficient_room",room=room,
                                           managers=len(missing),extra_leaf=int(not reuse and not review_only),required=cost))
            continue
        room-=cost
        token=uuid.uuid4().hex
        request=dict(parent=g,token=token,batch=batch,at=now)
        if reuse:
            request["reuse_leaf"]=reusable.pop()
            credits-=1
        pending.add(child)
        v["pending"][child]=request
        report["planned"].append(dict(group=group,child=child,first_leaf=request.get("reuse_leaf"),
                                      forecast_cost=cost,reserved_now=1))
        out[g].append(dict(role="manager",child=child,token=token,task_name=child.split("/")[-1],
                           action="check_native_then_spawn_or_reuse",**org_ledger.LIGHT))
    report.update(room_after_reservations=check_capacity(s,e),unallocated_forecast=room)
    return dict(batch=batch,by_parent=dict(out),preparation=plan,occupied=occupied(s),capacity=report)
