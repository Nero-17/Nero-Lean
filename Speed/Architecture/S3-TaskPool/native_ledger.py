"""NeroLean 12. Native task ledger with v10 compatibility. No remote execution."""
from __future__ import annotations
import argparse, collections, hashlib, json, sqlite3, time, uuid
from pathlib import Path
from graphlib import TopologicalSorter

def need(b, msg):
    if not b:
        raise ValueError(msg)

def label(s):
    need(isinstance(s,str) and 0 < len(s.strip()) <= 512 and s.isprintable(), "missing or invalid identifier")
    return s

def encode(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",",":"))

def digest(x):
    return hashlib.sha256(encode(x).encode()).hexdigest()

def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))

def admitted(conf):
    a=conf.get("gate",{})
    score=a.get("frs")
    return (type(score) in (float,int) and 80<=score<=100 and
            all(a.get(k) is True for k in ("hard","frozen","downstream")) and
            isinstance(a.get("evidence"),str) and bool(a["evidence"].strip()) and
            conf.get("paused",False) is False)

def spec(x):
    t=dict(id=label(x["id"]),group=label(x["group"]),task=x["task"],
           priority=x.get("priority",0),deps=x.get("deps",[]),slow=x.get("slow",False))
    need(isinstance(t["task"],str) and t["task"].strip(),"empty task")
    need(type(t["priority"])==int and type(t["slow"])==bool,"priority/slow")
    need(isinstance(t["deps"],list) and all(label(y) for y in t["deps"]),"deps")
    return t

def ingest(s, conf, now):
    pool=s["tasks"]
    fingerprints={digest(" ".join(x["spec"]["task"].split())):k for k,x in pool.items()}
    for raw in conf["tasks"]:
        t=spec(raw)
        key=t["id"]
        h=digest(" ".join(t["task"].split()))
        need(fingerprints.setdefault(h,key)==key,"duplicate assignment "+key)
        if key in pool:
            need(pool[key]["spec"]==t,"changed frozen assignment "+key)
        else:
            pool[key]=dict(spec=t,state="queued",at=now)
    graph={k:x["spec"]["deps"] for k,x in pool.items()}
    need(all(d in pool for deps in graph.values() for d in deps),"unknown predecessor")
    tuple(TopologicalSorter(graph).static_order())

def supply_group(s,conf,e,now):
    """Scoped, append-only supply from an original native parent or its reviewed lead."""
    group,worker=label(e["group"]),label(e["producer"])
    need(e["owner"]==s["owner"] and e["version"]==s["version"] and e["project"]==s["project"],"wrong scope")
    need(conf.get("producers",{}).get(group)==worker and
         e["reviewed"] is True and label(e["source"]),"unreviewed supply or undelegated group")
    tasks=e["tasks"]
    need(isinstance(tasks,list) and tasks and all(t["group"]==group for t in tasks),"cross-group supply")
    ids={label(t["id"]) for t in tasks}
    need(len(ids)==len(tasks) and not ids.intersection(s["tasks"]),"check previous upload before retry")
    ingest(s,{"tasks":tasks},now)
    for key in ids:
        s["tasks"][key].update(producer=worker,source=e["source"])
    return {"appended":len(ids),"group":group}

def ready_dep(s,k):
    return s["tasks"][k]["state"]=="delivered" and ("ticket" not in s["tasks"][k] or
        s["v11"]["cases"].get(k,{}).get("stage")=="returned")

def allowed(s,w):
    if "v12" in s:
        if w not in s["v12"]["roster"] or not s["workers"][w].get("enrolled"):return ()
        return s["v12"]["pool_scope"]
    return s.get("v11",{}).get("grants",{}).get(w,[s["workers"][w]["group"]])

def ordering(s):
    if "v12" in s:
        import org_ledger
        return org_ledger.order(s)
    return lambda x:(-x["spec"]["priority"],x["at"],x["spec"]["id"])

def available(s):
    pool=s["tasks"]
    if "v12" in s:
        import org_ledger
    return sorted((x for x in pool.values() if x["state"]=="queued" and
        ("v12" not in s or org_ledger.eligible(s,x)) and
        all(ready_dep(s,k) for k in x["spec"]["deps"])),
        key=ordering(s))

def packet(s, worker, now):
    q=s["workers"][worker]
    pending=s.get("v11",{}).get("parallel",{}).get("leases",{}).get(q["lease"],{})
    offered=("reconcile" if pending and now-q["seen"]>60 else
             "confirm_start" if pending.get("phase")=="sent" else
             "start_next_in_turn" if pending.get("op")=="same_turn" else
             "spawn_agent" if pending.get("op")=="spawn" else "followup_task")
    return dict(worker=worker,group=q["group"],version=s["version"],owner=s["owner"],
                lease=q["lease"],state=q["state"],sequence=[dict(s["tasks"][k]["spec"],**s["tasks"][k].get("ticket",{})) for k in q["ids"]],
                action={"idle":"supply","offered":offered,"running":"continue_in_turn",
                        "quarantine":"reconcile"}[q["state"]])

def fill(s, worker, now, peers=1):
    w=s["workers"][worker]
    need(w["state"]!="quarantine","reconcile previous writer")
    was_empty=not w["ids"]
    pool=available(s)
    quota=1 if "v12" in s else 3
    if was_empty and peers>1 and "v12" not in s:
        # A batch of explicit claims must have the same head-first fairness as refill.
        n=sum(x["spec"]["group"] in allowed(s,worker) for x in pool)
        quota=min(3,(n+peers-1)//peers)
    for x in pool:
        if len(w["ids"])>=quota:
            break
        if x["spec"]["group"] in allowed(s,worker):
            if w["ids"] and any(v["state"]=="idle" and v.get("enrolled") and x["spec"]["group"] in allowed(s,key)
                                for key,v in s["workers"].items() if key!=worker):
                break
            w["ids"].append(x["spec"]["id"])
            x.update(state="reserved",worker=worker)
    if was_empty and w["ids"]:
        w.update(state="offered",lease=uuid.uuid4().hex,seen=now)
    if not w["ids"]:
        w.update(state="idle",seen=now)
    return packet(s,worker,now)

def free_slots(s):
    # Transfer is evidence of capacity, never permission to steal a live lease.
    return s["limit"]+len(s.get("transferred",{}))-sum(bool(w["ids"]) for w in s["workers"].values())

def replenish(s, now, heads_only=False):
    """Offer idle members one head each before giving them extra work."""
    ws=s["workers"]
    room=free_slots(s)
    bygroup=collections.defaultdict(collections.deque)
    for x in available(s):
        bygroup[x["spec"]["group"]].append(x)
    sortkey=ordering(s)
    def best(who):
        choices=[bygroup[g] for g in allowed(s,who) if bygroup[g]]
        return min(choices,key=lambda d:sortkey(d[0]),default=None)
    chosen=[]
    for k,w in sorted(ws.items(),key=lambda item:item[1]["seen"]):
        if room<=0:
            break
        queue=best(k) if w["state"]=="idle" and w.get("enrolled") else None
        if queue:
            chosen.append(k)
            room-=1
            w.update(state="offered",lease=uuid.uuid4().hex,seen=now)
            x=queue.popleft()
            w["ids"].append(x["spec"]["id"])
            x.update(state="reserved",worker=k)
    for _ in range(0 if heads_only or "v12" in s else 2):
        for k in chosen:
            w=ws[k]
            if best(k):
                x=best(k).popleft()
                w["ids"].append(x["spec"]["id"])
                x.update(state="reserved",worker=k)
    return [packet(s,k,now) for k in chosen]

def plan(s, batch):
    """Plan an isolated GCE handoff. Never execute commands or credit proofs."""
    need(batch["version"]==s["version"] and batch["project"]==s["project"],"wrong batch")
    jobs=batch["jobs"]
    rows={label(j["id"]):j for j in jobs}
    need(len(rows)==len(jobs),"duplicate module")
    need(len({label(j.get("output",j["id"])) for j in jobs})==len(rows),"shared output")
    graph={k:j.get("deps",[]) for k,j in rows.items()}
    need(all(isinstance(ds,list) and all(d in rows for d in ds) for ds in graph.values()),"missing input")
    tuple(TopologicalSorter(graph).static_order())
    ok=set()
    result=dict(fast=[],slow=[],held={},repair=[],running=[],unverified=[])
    for k,j in rows.items():
        status=j["status"]
        need(status in ("pending","running","failed","passed"),"unknown status")
        if status=="passed":
            if j.get("verified") is True and label(j["receipt"]) and label(j["fingerprint"])==j["receipt_fingerprint"]:
                ok.add(k)
            else:
                result["unverified"].append(k)
        if status=="failed":
            result["repair"].append(k)
        if status=="running":
            result["running"].append(k)
    for k in TopologicalSorter(graph).static_order():
        if k in ok and not all(d in ok for d in graph[k]):
            ok.remove(k)
            result["unverified"].append(k)
    for j in sorted(jobs,key=lambda x:-x.get("priority",0)):
        if j["status"]!="pending":
            continue
        k=j["id"]
        missing=[d for d in graph[k] if d not in ok]
        if missing:
            result["held"][k]=missing
        else:
            slow=j.get("slow") or j.get("timeout") or j.get("seconds",0)>=120
            result["slow" if slow else "fast"].append(k)
    return result

def dispatch(s,e,now,hold,peers=1):
    op=e["op"]
    workers=s["workers"]
    if op=="adopt":
        # Accounting transfer of previously active, already staffed lanes only.
        need(e["owner"]==s["owner"] and e["version"]==s["version"] and
             e["native_checked"] is True and e["stable"] is True and label(e["pilot_receipt"])
             and s["refs"] and e["retired_old_slots"] is True,"verify pilot and retire old slots first")
        old=s.setdefault("transferred",{})
        for row in e["members"]:
            k,g=label(row["worker"]),label(row["group"])
            proof=label(row["handover"])
            need(k!=s["owner"] and k not in old and proof not in old.values() and
                 row["writer_stopped"] is True and label(row["prior_receipt"]),"unconfirmed transfer")
            w=workers.setdefault(k,dict(ids=[],group=g,lease="",state="idle",seen=now))
            need(w["group"]==g and w["state"]=="idle" and not w["ids"],"conflicting lease")
            need(not any(t.get("worker")==k for t in s["tasks"].values()),"already dispatched in v10")
            old[k]=proof
            w["enrolled"]=True
        need(s["limit"]+len(old)<=150,"handover exceeds project target")
        return {"transferred":len(old)}
    if op=="refill":
        need(e["owner"]==s["owner"],"original parent required")
        for row in e["idle"]:
            k,g=label(row["worker"]),label(row["group"])
            need(k!=s["owner"],"owner cannot be counted")
            w=workers.setdefault(k,dict(ids=[],group=g,lease="",state="idle",seen=now))
            need(w["group"]==g and w["state"]=="idle","worker not idle in that group")
            w["enrolled"]=True
        return {"offers":replenish(s,now)}
    if op=="withdraw":
        need(e["owner"]==s["owner"],"original parent required")
        workers[label(e["worker"])]["enrolled"]=False
        s.get("v11",{}).get("grants",{}).pop(e["worker"],None)
        return {"withdrawn":e["worker"]}
    if op=="plan":
        return plan(s,e["batch"])
    if op=="supply":
        need(e["owner"]==s["owner"],"original parent required")
        return {"ingested":len(s["tasks"])}
    if op=="scale":
        a,b=e["before"],e["after"]
        for window in (a,b):
            need(type(window["seconds"]) in (int,float) and window["seconds"]>0 and
                 isinstance(window["receipts"],list) and len(set(window["receipts"]))==len(window["receipts"]),
                 "supply timed unique verified receipts")
            for h in window["receipts"]:
                label(h)
        need(a["seconds"]==b["seconds"] and label(a["metric"])==b["metric"] and
             not set(a["receipts"]).intersection(b["receipts"]) and
             len(b["receipts"])>len(a["receipts"]) and e["stable"] is True and
             e["native_checked"] is True and label(e["evidence"]),"no comparable gain or unstable")
        key=digest(sorted(b["receipts"]))
        need(key not in s["used"] and digest(b) not in s["used"],"already scaled on this window")
        cap=e["limit"]
        old=len(s.get("transferred",{}))
        need(type(cap)==int and s["limit"]+old<cap<=min(len(s["v12"]["cards"]) if "v12" in s else 150,2*(s["limit"]+old)),"stage too large")
        s["limit"]=cap-old
        s["used"].extend([digest(b),key])
        return {"limit":cap}
    who=label(e["worker"])
    if op=="claim":
        need(who!=s["owner"],"owner cannot be counted")
        w=workers.setdefault(who,dict(ids=[],group=label(e["group"]),lease="",state="idle",seen=now))
        need(w["group"]==e["group"],"worker group mismatch")
        if w["ids"]:
            return packet(s,who,now)
        need(free_slots(s)>0,"stage full")
        return fill(s,who,now,peers)
    w=workers[who]
    need(e["lease"] and e["lease"]==w["lease"] and w["ids"],"stale lease")
    if op=="release":
        need(w["state"]=="quarantine" and e.get("writer_stopped") is True and label(e["evidence"]),
             "check old writer, artifacts and receipts before release")
        for k in w["ids"]:
            x=s["tasks"][k]
            x.update(state="queued")
            x.pop("worker",None)
        w.update(ids=[],state="idle",lease="",seen=now)
        return {"released":who}
    if op=="isolate":
        w.update(state="quarantine",reason=label(e["reason"]),enrolled=False)
        return {"held":who}
    key=label(e["id"])
    need(key==w["ids"][0],"not current head")
    if op in ("start","beat"):
        need(w["state"] in ("offered","running") and (op=="start" or w["state"]=="running"),"inactive")
        w.update(state="running",seen=now)
        if op=="start":
            # A native start confirms a real worker. Explicit withdrawal always wins.
            w.setdefault("enrolled",True)
        s["tasks"][key].update(state="running")
        if op=="start" and "v12" in s:s["tasks"][key].setdefault("began",now)
    elif op in ("submit","blocked"):
        need(w["state"]=="running","missing native start receipt")
        x=s["tasks"][key]
        ref=label(e["evidence"])
        if op=="submit":
            need(ref not in s["refs"],"receipt already credited")
            s["refs"][ref]=key
            x.update(state="delivered",at=now,evidence=ref)
        else:
            x.update(state="blocked",at=now,reason=ref)
        w["ids"].pop(0)
        w.update(seen=now)
        if hold:
            w.update(state="quarantine" if w["ids"] else "idle")
            return {"saved":key,"hold":True}
        if w["ids"]:
            s["tasks"][w["ids"][0]].update(state="running")
        else:
            w.update(state="idle")
        out=fill(s,who,now)
        if out["state"]=="offered":
            # The same native turn is still alive. Confirm the next start explicitly.
            out["action"]="start_next_in_turn"
        return out
    else:
        raise ValueError("unknown op")
    return packet(s,who,now)

def board(s,now,hold):
    ready=available(s)
    counts=collections.Counter(x["state"] for x in s["tasks"].values())
    live,missing,old=[],[],[]
    for k,w in s["workers"].items():
        if w["state"]=="running" and now-w["seen"]<=60 and not hold:
            live.append(k)
        if w["ids"] and now-w["seen"]>60:
            old.append(k)
        if len(w["ids"])<3 and w["state"]!="quarantine":
            missing.append(k)
    groups=collections.Counter(x["spec"]["group"] for x in ready)
    pending=[k for k,w in s["workers"].items() if w["state"]=="idle" and groups[w["group"]]]
    enrolled=collections.Counter(s["workers"][k]["group"] for k in pending if s["workers"][k].get("enrolled"))
    headroom=free_slots(s)
    shortages={g:n-enrolled[g] for g,n in groups.items() if n>enrolled[g]}
    buf=collections.Counter(w["group"] for w in s["workers"].values()
                            if w.get("enrolled") and w["state"]!="quarantine")
    assigned=collections.Counter(x["spec"]["group"] for x in s["tasks"].values()
                                 if x["state"] in ("running","reserved"))
    refill_by_group={g:3*n-assigned[g]-groups[g] for g,n in buf.items()
                     if 3*n>assigned[g]+groups[g]}
    followups=[dict(worker=k,group=w["group"],id=w["ids"][0],age_s=int(now-w["seen"]))
               for k,w in s["workers"].items() if w["state"]=="offered" and not hold]
    if "v11" in s:
        followups=[r for r in followups if packet(s,r["worker"],now)["action"]=="followup_task"]
    extra={}
    target=[100,150]
    shortage=max(0,300-len(ready)-counts["reserved"])
    if "v12" in s:
        import org_ledger
        extra["v12"]=org_ledger.dashboard(s,now,hold,ready)
        if "v13" in s:
            import reinforce_team
            extra["v13"]=reinforce_team.dashboard(s,hold)
        target=counts["running"]+counts["reserved"]+len(ready)
        shortage=0
        refill_by_group={}
        missing=[]
        pending=[k for k,w in s["workers"].items() if w["state"]=="idle" and w.get("enrolled")
                 and any(groups[g] for g in allowed(s,k))]
        shortages={g:n for g,n in groups.items() if not any(g in allowed(s,w) for w in pending)}
    return dict(project=s["project"],version=s["version"],owner=s["owner"],hold=hold,**extra,
                free_slots=0 if hold else headroom,followups=followups,
                stage_full=not hold and bool(ready) and headroom==0,
                ready_without_idle={} if hold else shortages,
                group_shortfall={} if hold else refill_by_group,
                need_supply=not hold and (bool(refill_by_group) or len(ready)<max(1,headroom))
                    and ("v12" not in s or not extra["v12"]["all_returned"]),
                renew_now=[] if hold else pending,
                overdue_renew=[] if hold else [k for k in pending if now-s["workers"][k]["seen"]>30],
                supply_needed=shortage,
                limit=s["limit"]+len(s.get("transferred",{})),transferred=list(s.get("transferred",{})),
                shared_limit=s["limit"],target=target,counts=counts,ready=groups,
                oldest_ready_s=int(max([now-x["at"] for x in ready] or [0])),
                reserve_short=missing,stale=old,live_receipts_60s=live,
                offered=[k for k,w in s["workers"].items() if w["state"]=="offered"],
                isolated=[k for k,w in s["workers"].items() if w["state"]=="quarantine"],
                proof_acceptance=None,active_native_count=None,
                **({"v11":__import__("handoff_api").desk(s),"parallel_team":__import__("parallel_team").summary(s,now,hold)}
                   if "v11" in s else {}))

def pulse(config,now=None):
    """Single bounded read. Never claim, ingest, wake, or open a write transaction."""
    path=Path(config).resolve()
    root=path.parent/"nero10-private"
    db=root/"state.sqlite3"
    need(not root.is_symlink() and not db.is_symlink(),"linked ledger")
    con=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=0.25)
    try:
        data=con.execute("SELECT data FROM state WHERE id=1").fetchone()[0]
    finally:
        con.close()
    s=json.loads(data)
    conf=read(path)
    need((s["project"],s["version"])==(conf["project"],conf["version"]),"frozen version or project mismatch")
    hold=s["paused"] or not admitted(conf) or any((p/name).exists()
           for p in (root,path.parent) for name in ("STOP","PAUSE"))
    t=time.time() if now is None else now
    b=board(s,t,hold)
    b["as_of"]=t
    b["recent_deliveries"]={str(d):sum(x["state"]=="delivered" and t-d<x["at"]<=t
                                for x in s["tasks"].values()) for d in (60,300)}
    return b

def handoff11(s,e,work,now,hold):
    """A live worker accepts the next eligible head in the submission itself."""
    import handoff_api, parallel_team, re
    who=handoff_api.native(e["worker"])
    need(who!="/root" and e["actor"]==who and e["take11"] is True and
         all(e[k]==s[k] for k in ("project","owner","version")),"live worker and original scope required")
    key=label(e["id"])
    task=s["tasks"][key]
    w=s["workers"][who]
    need(task.get("worker")==who and task["spec"]["group"] in s["v11"]["groups"],
         "unmapped assignment or different worker")
    need(re.fullmatch(r"work/[^#]+\.lean#[0-9a-fA-F]{64}",label(e["evidence"])), "expected work/path.lean#SHA256")
    reserved=len(w["ids"])>1
    hold=hold or w.get("enrolled") is False
    result=dispatch(s,e,now,hold)
    handoff_api.candidate(s,key,work,now,e["evidence"])
    c=s["v11"]["cases"][key]
    need(c["stage"]=="verify","check frozen output path and full SHA256")
    out=dict(worker=who,submitted=key,at=now,previous=e["lease"],source=c["source"],next_id=None,
             mode="held" if hold else "empty")
    if not hold and w["ids"]:
        head=w["ids"][0]
        next_task=s["tasks"][head]
        need(next_task["worker"]==who and next_task["spec"]["group"] in allowed(s,who)
             and all(ready_dep(s,d) for d in next_task["spec"]["deps"]),"not eligible to continue")
        if w["state"]=="offered":
            result=dispatch(s,dict(op="start",worker=who,lease=w["lease"],id=head),now,False)
        need(w["state"]=="running" and next_task["state"]=="running","lost active lease")
        out.update(next_id=head,next_lease=w["lease"],mode="reserved" if reserved else "pool")
        parallel_team.start(s,now)["history"].append(dict(worker=who,op="handoff11",head=head,at=now,continued=True))
    s["v11"].setdefault("handoffs",{})[key]=out
    return dict(result,handoff11=out)

def replay11(s,e,now,hold):
    r=s["v11"]["handoffs"][e["id"]]
    need(e["take11"] is True and e["worker"]==e["actor"]==r["worker"] and e["lease"]==r["previous"]
         and s["tasks"][e["id"]]["evidence"]==e["evidence"] and
         all(e[k]==s[k] for k in ("project","owner","version")),"conflicting retry")
    w=s["workers"][e["worker"]]
    active=(not hold and w.get("enrolled") is not False and r["next_id"] and w["state"]=="running" and
            w["lease"]==r["next_lease"] and w["ids"][0]==r["next_id"])
    result=packet(s,e["worker"],now) if active else dict(action="reconcile",sequence=[],hold=hold)
    return dict(replies=[dict(result,replayed=True,handoff11=r)],offers=[],board=board(s,now,hold))

def run(config,events=(),now=None,expected=None):
    started=time.monotonic()
    confpath=Path(config).resolve()
    root=confpath.parent/"nero10-private"
    need(not root.is_symlink(),"linked private root")
    root.mkdir(exist_ok=True,mode=0o700)
    db=root/"state.sqlite3"
    need(not db.is_symlink(),"linked database")
    verified={}
    prefetch=None
    if db.is_file() and events and all(e.get("op") in
            ("beat","start","submit","split11","supply","claim","pool11","refill") for e in events):
        import handoff_api
        prefetch=handoff_api.prefetch(confpath,now if now is not None else time.time())
    for i,event in enumerate(events):
        if event.get("op")=="collect11":
            from batch_receipts import collect
            conf=read(confpath)
            verified[i]=(conf["project"],conf["version"],collect(confpath.parent,conf["project"],event["batch"]))
    con=sqlite3.connect(db,timeout=12,isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY, data TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS journal(seq INTEGER PRIMARY KEY, at REAL, event TEXT, reply TEXT)")
        row=con.execute("SELECT data FROM state WHERE id=1").fetchone()
        s=json.loads(row[0]) if row else None
        if expected is not None:
            need(s and all(s[k]==expected.get(k) for k in ("owner","version","project")),"project changed")
        now=time.time() if now is None else now
        # Stop survives missing or corrupted input.
        if len(events)==1 and events[0].get("op")=="stop":
            (root/"STOP").touch()
            if s:
                s["paused"]=True
            out={"hold":True}
        else:
            conf=read(confpath)
            project,version=label(conf["project"]),label(conf["version"])
            if s is None:
                need(events and events[0]["op"]=="init" and admitted(conf),"init with reviewed evidence first")
                s=dict(project=project,version=version,owner=label(events[0]["owner"]),tasks={},workers={},
                       limit=1,used=[],paused=False,refs={})
            need((s["project"],s["version"])==(project,version),"frozen version or project mismatch")
            def stopped():
                return any((p/name).exists() for p in (root,root.parent) for name in ("STOP","PAUSE"))
            replies=[]
            if admitted(conf) and not s["paused"] and not stopped():
                if "v12" in s:
                    need(all(t["id"] in s["tasks"] for t in conf["tasks"]),"use the frozen paper map")
                ingest(s,conf,now)
            for index,e in enumerate(events):
                op=e["op"]
                if op=="resume":
                    need(len(events)==1 and e["owner"]==s["owner"] and label(e["user_authorization"]) and
                         admitted(conf) and not stopped(),"explicit authorization and cleared project stop required")
                    s["paused"]=False
                    continue
                hold=s["paused"] or stopped() or not admitted(conf)
                need(not hold or op in ("submit","blocked","isolate"),"paused or admission failed")
                if op.endswith("13"):
                    import reinforce_team
                    replies.append(reinforce_team.action(s,e,now,conf))
                    continue
                if "v13" in s:
                    import reinforce_team, redistribute
                    reinforce_team.guard(s,e)
                if "v12" in s:
                    import org_ledger
                    org_ledger.guard(s,e)
                if "v13" in s and op in ("wave12","scale"):
                    replies.append((redistribute.reserve if op=="wave12" else redistribute.scale)(s,e,now))
                    continue
                if op.endswith("12"):
                    import org_ledger
                    replies.append(org_ledger.action(s,e,now))
                    if "v13" in s and op=="pool12":redistribute.check_capacity(s,e)
                    continue
                if "take11" in e:
                    need(op=="submit" and "v11" in s,"take11 only on native11 submission")
                    if e["id"] in s["v11"].get("handoffs",{}):
                        need(len(events)==1,"already committed, check batch before retry")
                        return replay11(s,e,now,hold)
                    replies.append(handoff11(s,e,confpath.parent,now,hold))
                    continue
                if op=="init":
                    need(e["owner"]==s["owner"],"wrong native owner")
                    continue
                if op=="supply" and "tasks" in e:
                    replies.append(supply_group(s,conf,e,now))
                elif op in ("parallel_team","sent11"):
                    import parallel_team
                    replies.append(parallel_team.plan(s,e,now))
                elif op.endswith("11"):
                    import handoff_api
                    if index in verified:
                        need(verified[index][:2]==(project,version),"receipt scope changed")
                    replies.append(handoff_api.action(s,dict(e,_rows=verified[index][2] if index in verified else []),confpath.parent,now))
                else:
                    peers=1
                    if op=="claim":
                        names={e["worker"]}
                        for later in events[index+1:]:
                            if later["op"]!="claim":
                                break
                            if later["group"]==e["group"] and not s["workers"].get(later["worker"],{}).get("ids"):
                                names.add(later["worker"])
                        peers=len(names)
                    if "v11" in s and not hold:
                        import parallel_team
                        parallel_team.before(s,e,now)
                    replies.append(dispatch(s,e,now,hold,peers))
                    if "v11" in s and not hold:
                        parallel_team.after(s,e,now)
                    if op=="submit" and not hold and "v11" in s:
                        import handoff_api
                        handoff_api.candidate(s,e["id"],confpath.parent,now,e["evidence"])
            hold=s["paused"] or stopped() or not admitted(conf)
            notifications=[]
            if prefetch and not hold:
                notifications=handoff_api.consume(s,confpath.parent,prefetch,now)
            offers=[]
            if not hold and "v12" in s:
                import org_ledger
                org_ledger.refresh(s,now)
                if events and any(e["op"] not in ("enable13","tick13","reconcile13") for e in events):offers=replenish(s,now)
            elif not hold and any(e["op"] in ("submit","blocked","scale","supply","adopt","pool11","split11","compose11","return11") for e in events):
                offers=replenish(s,now)
            if not hold and events and "v11" in s:
                import parallel_team
                parallel_team.track(s,now)
            if stopped() and events:
                need(all(r.get("hold") or "held" in r for r in replies) and not offers,
                     "stop changed during transaction, retry in-flight receipts")
                hold=True
            out=dict(replies=replies,offers=offers,board=board(s,now,hold))
            if notifications:out["receipt_updates"]=notifications
            if hold:
                need(all(x.get("op") in ("submit","blocked","isolate") for x in events),"dispatch stopped")
        if s:
            con.execute("INSERT OR REPLACE INTO state VALUES(1,?)",(encode(s),))
        if events:
            con.execute("INSERT INTO journal(at,event,reply) VALUES(?,?,?)",(now,encode(events),encode(out)))
        if (any("take11" in e for e in events) or
                (events and s and "v12" in s and events[0]["op"]!="stop")) and not hold:
            final_conf=read(confpath)
            need(not stopped() and admitted(final_conf) and
                 (final_conf["project"],final_conf["version"])==(project,version),"gate changed, reconcile")
        con.commit()
        if any("take11" in e for e in events):
            out["ledger_ms"]=round((time.monotonic()-started)*1000,2)
        return out
    finally:
        con.close()

def foreground(config,source,emit,idle=120):
    """Foreground only. Read explicit commands. Never poll, auto-wake or retry."""
    import queue, threading
    incoming=queue.Queue(1)
    def reader():
        try:
            for line in source:
                if isinstance(line,bytes):
                    line=line.decode("utf8")
                incoming.put(line.strip())
                if line.strip() in ("quit","stop"):
                    return
        finally:
            incoming.put(None)
    def status():
        b=pulse(config)
        return {k:b[k] for k in ("project","owner","version","as_of","hold","limit","free_slots",
                "counts","ready","followups","live_receipts_60s","stale","recent_deliveries","oldest_ready_s","group_shortfall")}
    first=status()
    emit(first)
    if first["hold"]:
        return
    thread=threading.Thread(target=reader,daemon=True)
    thread.start()
    deadline=time.monotonic()+600
    for _ in range(200):
        try:
            line=incoming.get(timeout=max(0,min(idle,deadline-time.monotonic())))
        except queue.Empty:
            return
        if line is None or line=="quit" or time.monotonic()>=deadline:
            return
        if not line:
            continue
        try:
            if line=="stop":
                emit(run(config,[dict(op="stop")],expected=first))
                return
            b=status()
            need(all(first[k]==b[k] for k in ("owner","version","project")),"project changed")
            if line=="pulse" or b["hold"]:
                emit(b)
                if b["hold"]:
                    return
                continue
            events=json.loads(line)
            need(isinstance(events,list) and events and all(isinstance(e,dict)
                 and e.get("op") not in ("resume","init","stop") for e in events),"expected event batch")
            out=run(config,events,expected=first)
            emit(out)
            if out["board"]["hold"]:
                return
        except Exception as error:
            emit({"error":str(error),"reconcile_before_retry":True})
            return

def main(argv,strict=False):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("config",type=Path)
    p.add_argument("--compact13",action="store_true")
    g=p.add_mutually_exclusive_group()
    g.add_argument("--outline_map",type=Path)
    g.add_argument("--enable12",type=Path)
    g.add_argument("--wave12",type=Path)
    g.add_argument("--enable13",type=Path)
    g.add_argument("--wave13",type=Path)
    g.add_argument("--pulse",action="store_true")
    g.add_argument("--foreground",action="store_true")
    g.add_argument("--events",type=Path)
    g.add_argument("--plan",type=Path)
    g.add_argument("--refill",type=Path)
    g.add_argument("--claim",nargs=2,metavar=("NATIVE_ID","GROUP"))
    g.add_argument("--start",nargs=3,metavar=("NATIVE_ID","LEASE","ID"))
    g.add_argument("--submit",nargs=4,metavar=("NATIVE_ID","LEASE","ID","EVIDENCE"))
    g.add_argument("--init",metavar="ORIGINAL_THREAD_ID")
    g.add_argument("--stop",action="store_true")
    g.add_argument("--enable11",type=Path)
    g.add_argument("--inbox11")
    g.add_argument("--collect11")
    g.add_argument("--sync11",action="store_true")
    g.add_argument("--parent11",metavar="PARENT_OR_all")
    g.add_argument("--parallel_team",type=Path,metavar="WAVE_JSON")
    g.add_argument("--handoff11",nargs=4,metavar=("WORKER","LEASE","ID","EVIDENCE"))
    args=p.parse_args(argv)
    if args.outline_map:
        import org_ledger
        print(encode(org_ledger.prepare(read(args.outline_map))))
        return 0
    if strict==13 and not any((args.init,args.enable13,args.stop,args.pulse)):
        import handoff_api
        need("v13" in handoff_api.snapshot(args.config),"activate v13 first")
    if strict and not any((args.init,args.enable12,args.enable13,args.stop,args.pulse)):
        import handoff_api
        need("v12" in handoff_api.snapshot(args.config),"activate reviewed paper map first")
    if args.handoff11:
        from handoff_api import snapshot
        scope=snapshot(args.config)
        worker,lease,key,evidence=args.handoff11
        e=dict(op="submit",worker=worker,lease=lease,id=key,evidence=evidence,actor=worker,take11=True,
               **{k:scope[k] for k in ("project","version","owner")})
        out=run(args.config,[e],expected=scope)
        print(encode(dict(out["replies"][0],ledger_ms=out.get("ledger_ms"))))
        return 0
    if args.parent11:
        import parallel_team
        print(encode(parallel_team.view(args.config,args.parent11)))
        return 0
    if args.foreground:
        import sys
        # Avoid a daemon holding Python's buffered stdin lock during idle exit.
        foreground(args.config,sys.stdin.buffer.raw,lambda x:print(json.dumps(x,separators=(",",":")),flush=True))
        return 0
    if args.pulse:
        print(encode(pulse(args.config)))
        return 0
    events=read(args.events) if args.events else []
    if args.enable12:events=[dict(op="enable12",actor="/root",mapping=read(args.enable12))]
    if args.enable13:events=[dict(read(args.enable13),op="enable13")]
    if args.wave13:events=[dict(read(args.wave13),op="wave13")]
    if args.wave12:events=[dict(read(args.wave12),op="wave12")]
    if args.parallel_team:events=[dict(read(args.parallel_team),op="parallel_team")]
    if args.enable11:events=[dict(op="enable11",mapping=read(args.enable11))]
    if args.inbox11 or args.collect11 or args.sync11:
        import handoff_api
        if args.inbox11:
            print(encode(handoff_api.inbox(handoff_api.snapshot(args.config),args.inbox11)))
            return 0
        events=handoff_api.batches(args.config,args.collect11)
        if not events:
            print(encode(dict(replies=[],offers=[],board=pulse(args.config))))
            return 0
    if args.plan: events=[dict(op="plan",batch=read(args.plan))]
    if args.refill: events=[dict(read(args.refill),op="refill")]
    if args.init: events=[dict(op="init",owner=args.init)]
    if args.stop: events=[dict(op="stop")]
    if args.claim: events=[dict(op="claim",worker=args.claim[0],group=args.claim[1])]
    if args.start: events=[dict(op="start",worker=args.start[0],lease=args.start[1],id=args.start[2])]
    if args.submit: events=[dict(op="submit",worker=args.submit[0],lease=args.submit[1],id=args.submit[2],evidence=args.submit[3])]
    need(isinstance(events,list),"expected JSON array")
    result=run(args.config,events)
    if args.compact13:result.pop("board",None)
    print(encode(result))
    return 0
