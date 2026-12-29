"""Native-only v12. Mutations run inside native_ledger's single ledger transaction."""
from collections import Counter, defaultdict
import re
import uuid
import critical_path
from outline_map import compile_map
from native_ledger import need, label, digest, ingest, spec, free_slots, replenish
import handoff_api
import parallel_team

ROOT = "/root"
LIGHT = dict(model="gpt-6.3-astra",reasoning_effort="low",fork_turns="none")
FIELDS = ("target","inputs","output","hints","acceptance")


def scope(s, e):
    need(all(e.get(k)==s[k] for k in ("project","owner","version")), "wrong native scope")
    return handoff_api.native(e["actor"])


def prepare(m):
    tree = compile_map(m)
    for path in tree["managers"]:
        need(re.fullmatch(r"/root(?:/[a-z0-9_]+)*",path),"use lower-case native task names")
    verifier = handoff_api.native(m["verifier"])
    need(verifier not in tree["managers"] and parallel_team.parent(verifier) in tree["managers"],
         "reserve an independent verifier leaf")
    # Same validation in paper mode, without opening a database.
    ingest({"tasks":{}},tree,0)
    return tree


def install(s,m,now):
    tree = prepare(m)
    need(m.get("shared_pool") is True and m.get("reviewed") is True and label(m.get("freeze_evidence")),"paper map not reviewed")
    need(label(m.get("verifier_id"))!=s["owner"],"independent native verifier required")
    need(all(s[k]==m[k] for k in ("project","owner","version")),"foreign map")
    if "v12" in s:
        need(s["v12"]["digest"]==digest(m),"map frozen, reconcile before replacing")
        return tree["counts"]
    v = s.get("v11",{})
    need(not any(x["ids"] or x["state"]!="idle" for x in s["workers"].values()),
         "drain or reconcile existing leases before switching")
    cards={x["id"]:x for x in tree["tasks"]}
    occupied=set()
    for k,x in s["tasks"].items():
        if k in cards:
            need(x["state"]=="queued" and x["spec"]==spec(cards[k]) and
                 all(x.get("ticket",{}).get(f,cards[k][f])==cards[k][f] for f in FIELDS),
                 "existing assignment needs reconciliation")
        else:
            need(x["state"]=="delivered" and v.get("cases",{}).get(k,{}).get("stage")=="returned",
                 "unreconciled old work "+k)
            occupied.add(x.get("ticket",{}).get("output","").casefold())
    need(not any(t["output"].casefold() in occupied for t in cards.values()),"old output collision")
    need(not set(tree["managers"]).intersection(s["workers"]),"previous workers cannot double as managers")
    handoff_api.install(s,dict(m,groups=tree["groups"]),now)
    ingest(s,tree,now)
    for k,t in cards.items():
        s["tasks"][k].update(source=t["source"],splitter=t["group"],producer=t["group"],
                             ticket={f:t[f] for f in FIELDS})
    for w in s["workers"].values():
        w["enrolled"]=False
    s["v11"]["grants"]={}
    s["v12"]=dict(since=now,digest=digest(m),counts=tree["counts"],managers=tree["managers"],
        cards=cards,active={ROOT:s["owner"]},pending={},roster={},failures={},receipts={},
        verifier_id=m["verifier_id"],escalations={},history=[],waves={},pool_scope=list(tree["groups"]),helpers={})
    return tree["counts"]


def eligible(s,x):
    v=s["v12"]
    return x["spec"]["id"] not in s.get("v13_partition",{}).get("isolated",()) and x["spec"]["id"] in v["cards"] and x["spec"]["group"] in v["active"]


def weights(s):
    scores=critical_path.rank(s)
    for target,helpers in s["v12"]["helpers"].items():
        if target in scores:
            for k in helpers:
                if k in scores:scores[k]=max(scores[k],scores[target]-1)
    return scores


def order(s):
    scores=weights(s)
    return lambda x:(-scores.get(x["spec"]["id"],0),-x["spec"]["priority"],x["at"],x["spec"]["id"])


def worker(s,w):
    v=s["v12"]
    need(w not in v["managers"] and w!=s["v11"]["verifier"] and w in v["roster"],
         "production restricted to registered native leaves")
    return w


def register(s,w,identity):
    v=s["v12"]
    need(w not in v["managers"] and w!=s["v11"]["verifier"] and
         parallel_team.parent(w) in v["active"] and parallel_team.parent(w) in v["pool_scope"] and
         re.fullmatch("[a-z0-9_]+",w.split("/")[-1]),"invalid worker leaf")
    need(label(identity)!=v["verifier_id"] and identity not in v["active"].values() and
         identity not in (i for p,i in v["roster"].items() if p!=w),"native identity already assigned")
    need(v["roster"].setdefault(w,identity)==identity,"native id changed")


def verified(e):
    need(e.get("native_checked") is True and e.get("light") is True and label(e.get("evidence")),
         "native receipt and Light check required")


def reserve(s,e,now):
    """Nonblocking fan-out for all confirmed parents, capped by the current measured stage."""
    v=s["v12"]
    actor=scope(s,e)
    verified(e)
    need(actor in v["active"] and e.get("stable") is True and label(e.get("pilot_receipt")),
         "check stability and native pilot")
    batch=label(e["batch"])
    need(batch not in v["waves"],"inspect existing wave, do not resend")
    v["waves"][batch]=now
    cap=s["limit"]+len(s.get("transferred",{}))
    # One section, subsection and result lead per authorized leaf at most.
    result=defaultdict(list)
    paths=v["managers"]
    from native_ledger import ready_dep
    # A completed or waiting subtree cannot monopolize a small pilot.
    demand=Counter()
    for k,score in weights(s).items():
        x=s["tasks"][k]
        if x["state"] not in ("queued","reserved","running") or not all(ready_dep(s,d) for d in x["spec"]["deps"]):
            continue
        path=x["spec"]["group"]
        while path:
            demand[path]=max(demand[path],score)
            path=paths[path]
    for child,parent in sorted(paths.items(),key=lambda x:(-x[0].count("/"),-demand[x[0]],x[0])):
        if not demand[child]:continue
        if parent not in v["active"] or child in v["active"] or child in v["pending"]:
            continue
        if actor not in (ROOT,parent):
            continue
        depth=child.count("/")-1
        if sum(p.count("/")-1==depth and bool(demand[p]) for p in (*v["active"],*v["pending"]))>=cap:
            continue
        token=uuid.uuid4().hex
        v["pending"][child]=dict(parent=parent,token=token,batch=batch,at=now)
        result[parent].append(dict(role="manager",child=child,token=token,
            action="check_native_then_spawn_or_reuse",task_name=child.split("/")[-1],**LIGHT))
    # Assign already registered workers first. New leaves never consume reserved or in-flight work.
    replenish(s,now,heads_only=True)
    parallel_team.track(s,now)
    from native_ledger import available
    p=parallel_team.start(s,now)
    room=free_slots(s)
    for x in available(s):
        if room<=0:break
        parent=x["spec"]["group"]
        if actor not in (ROOT,parent):continue
        key=x["spec"]["id"]
        w=parent+"/solver_"+uuid.uuid4().hex[:12]
        need(w not in s["workers"] and w!=s["v11"]["verifier"],"worker path collision")
        lease=uuid.uuid4().hex
        x.update(state="reserved",worker=w)
        s["workers"][w]=dict(ids=[key],group=parent,lease=lease,state="offered",seen=now)
        p["leases"][lease]=dict(worker=w,parent=parent,op="spawn",head=key,at=now,phase="reserved")
        room-=1
    for parent,items in parallel_team.assignments(s,now,None if actor==ROOT else actor).items():
        for item in items:
            entry=p["leases"][item["lease"]]
            if entry.get("wave12") or entry["phase"]=="sent":continue
            entry["wave12"]=batch
            result[parent].append(dict(item,role="worker"))
    return dict(batch=batch,by_parent=dict(result))


def guard(s,e):
    """Every alias, including the old CLI, passes this policy while a map is active."""
    op=e["op"]
    v=s["v12"]
    if op in ("submit","beat","start","blocked","claim"):
        w=worker(s,e["worker"])
        need(e.get("actor",w)==w,"manager cannot produce for a worker")
        if op=="submit":need(e.get("take11") is True,"use verified handoff")
        if op in ("start","claim"):need(s["workers"][w].get("enrolled"),"worker withdrawn")
        if op=="start" and s["workers"][w]["state"]!="running":
            offer=s["v11"].get("parallel",{}).get("leases",{}).get(e["lease"])
            need(offer and offer.get("phase")=="sent","parent must acknowledge the dispatch")
    elif op=="return11":
        need(e["actor"] in v["active"] and e["id"] in v["cards"],"review by active manager only")
    elif op=="collect11":
        need(e["actor"]==s["v11"]["verifier"],"only the independent verifier collects")
    elif op=="scale":
        need(scope(s,e)==ROOT and e.get("lifecycle_checked") is True and label(e["pilot_receipt"]),
             "verify pilot lifecycle before scaling")
    elif op=="sent11":
        verified(e)
        need(e["actor"] in v["active"],"unconfirmed parent")
        register(s,e["worker"],e["native_id"])
        s["workers"][e["worker"]]["enrolled"]=True
    elif op in ("withdraw","release","isolate","plan","resume"):
        return
    elif op not in ("enable12","wave12","manager12","pool12","reconcile12","unblock12","assist12"):
        raise ValueError("operation outside v12 policy: "+op)

def action(s,e,now):
    if e["op"]=="enable12":
        need(e.get("actor")==ROOT,"original manager only")
        return install(s,e["mapping"],now)
    actor=scope(s,e)
    v=s["v12"]
    need(actor in v["active"],"unconfirmed supervisor")
    if e["op"]=="wave12":
        return reserve(s,e,now)
    if e["op"] in ("manager12","reconcile12"):
        child=e["child"]
        r=v["pending"].get(child)
        need(r and r["parent"]==actor and r["token"]==e["token"],"incorrect manager lease")
        verified(e)
        if e["op"]=="manager12":
            ident=label(e["native_id"])
            need(ident not in (*v["active"].values(),*v["roster"].values(),v["verifier_id"]),
                 "native identity cannot hold two roles")
            v["active"][child]=ident
        else:
            need(e.get("confirmed_absent") is True,"check original parent before reissue")
        del v["pending"][child]
        v["history"].append(dict(op=e["op"],child=child,at=now,evidence=e["evidence"]))
        return dict(child=child,confirmed=child in v["active"])
    if e["op"]=="pool12":
        verified(e)
        need(actor==ROOT and e["members"],"root must check existing leaves")
        for row in e["members"]:
            w=row["worker"]
            register(s,w,row["native_id"])
            group=parallel_team.parent(w)
            x=s["workers"].setdefault(w,dict(ids=[],group=group,lease="",state="idle",seen=now))
            need(x["state"]=="idle" and not x["ids"],"worker already occupied")
            x.update(group=group,enrolled=True)
        return dict(registered=len(e["members"]))
    if e["op"]=="assist12":
        k=e["id"]
        parent=v["cards"][k]
        g=parent["group"]
        need(actor in (ROOT,g) and e.get("reviewed") is True and label(e["evidence"]) and
             s["tasks"][k]["state"] in ("running","blocked","reserved","queued"),
             "not a live target or missing review")
        targets={x["target"] for x in v["cards"].values()}
        rows=[]
        for x in e["tasks"]:
            need(x.get("kind")=="support" and x.get("deps")==[] and x["target"] not in targets and
                 type(x["seconds"]) is int and x["seconds"]>0,"new independent frozen card required")
            targets.add(x["target"])
            rows.append(dict(x,group=g,source=parent["source"]))
        # Use v11's path, id, content and cycle checks. No change to the original writer or deps.
        handoff_api.action(s,dict(op="split11",owner=s["owner"],version=s["version"],group=g,
            source=parent["source"],actor=g,reviewed=True,tasks=rows),None,now)
        for t in rows:
            i=t["id"]
            v["cards"][i]=t
            v["helpers"].setdefault(k,[]).append(i)
            s["tasks"][i]["ticket"]["assist_for"]=k
        v["history"].append(dict(op="assist",id=k,at=now,evidence=e["evidence"],ids=[r["id"] for r in rows]))
        return dict(assisting=k,appended=len(rows))
    if e["op"]=="unblock12":
        k=e["id"]
        x=s["tasks"][k]
        need(x["state"]=="blocked" and actor in (ROOT,x["splitter"]) and
             e.get("writer_stopped") is True and label(e.get("evidence")),"reconcile writer and obstacle")
        v["history"].append(dict(op="unblock",id=k,reason=x["reason"],evidence=e["evidence"],at=now))
        x.update(state="queued",at=now)
        x.pop("worker",None)
        x.pop("began",None)
        return dict(queued=k)
    raise ValueError("unknown v12 event")


def refresh(s,now):
    """Return failed jobs to the ranked pool, preserving immutable attempt records."""
    v=s["v12"]
    old=s["v11"]
    for k,c in list(old["cases"].items()):
        if k not in v["cards"] or c["stage"]!="repair":continue
        x=s["tasks"][k]
        need(x["state"]=="delivered","unexpected repair state")
        old["archive"].append(dict(c,id=k,handoff=old.get("handoffs",{}).pop(k,None)))
        del old["cases"][k]
        v["failures"][k]=v["failures"].get(k,0)+1
        x.update(state="queued",at=now)
        x.pop("worker",None)
        x.pop("began",None)
        x["ticket"]["first_error"]=c.get("error") or "inspect failed receipt"
        x["ticket"]["failed_receipt"]=c["receipt"]
        v["escalations"][k]=dict(to=x["splitter"],previous=c["worker"],
             first_error=x["ticket"]["first_error"],at=now,attempt=v["failures"][k])
    for k in list(v["escalations"]):
        if old["cases"].get(k,{}).get("stage")=="returned":
            del v["escalations"][k]


def dashboard(s,now,hold,ready):
    v=s["v12"]
    stages=s["v11"]["cases"]
    counts=Counter()
    full=Counter()
    joins=[]
    for k,t in v["cards"].items():
        for who in handoff_api.route(s,k):
            full[who]+=1
            if stages.get(k,{}).get("stage")=="returned":counts[who]+=1
        if t.get("kind")=="join" and stages.get(k,{}).get("stage")!="returned":
            joins.append(k)
    levels={p:dict(returned=counts[p],total=n) for p,n in full.items()}
    aid={k:dict(manager=v["cards"][k]["group"],writer=s["tasks"][k].get("worker"),helpers=rows,
                returned=[i for i in rows if stages.get(i,{}).get("stage")=="returned"])
         for k,rows in v["helpers"].items()}
    return dict(planned=v["counts"],current_work=len(v["cards"]),assistance=aid,
        confirmed_managers=len(v["active"]),
        registered_leaves=len(v["roster"]),pending_managers={} if hold else v["pending"],
        elapsed_s=int(now-v["since"]),ready=0 if hold else len(ready),
        bottlenecks=critical_path.bottlenecks(s),escalations=v["escalations"],
        reviews=levels,open_joins=joins,all_returned=counts[ROOT]==full[ROOT] and not s.get("v13_partition",{}).get("isolated"),
        final_acceptance=None)
