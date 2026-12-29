"""Native parent fan-out. The host, never Python, creates or resumes a native child."""
from collections import Counter
import time, re, uuid
from native_ledger import need,label,packet,available,free_slots,replenish,allowed,read,admitted
from handoff_api import native,snapshot

def parent(w):
    return native(w).rsplit("/",1)[0]

def start(s,now):
    return s["v11"].setdefault("parallel",dict(since=now,leases={},history=[],batches={}))

def track(s,now):
    p=start(s,now)
    for w,x in s["workers"].items():
        if not w.startswith("/root/") or x["state"]!="offered":continue
        lease=x["lease"]
        if lease not in p["leases"]:
            p["leases"][lease]=dict(worker=w,parent=parent(w),op="reuse",at=x["seen"],
                head=x["ids"][0],phase="reserved")
    return p

def assignments(s,now,only=None,brief=False):
    p=s["v11"].get("parallel",{})
    out={}
    for w,x in s["workers"].items():
        if x["state"]!="offered" or not w.startswith("/root/"):continue
        lead=parent(w)
        if only and only!=lead:continue
        ent=p.get("leases",{}).get(x["lease"],{})
        op=ent.get("op","reuse")
        age=max(0,int(now-x["seen"]))
        action=("reconcile" if age>60 else "confirm_start" if ent.get("phase")=="sent" else
                "start_next_in_turn" if op=="same_turn" else "spawn_agent" if op=="spawn" else "followup_task")
        if brief:
            item=dict(worker=w,action=action,age_s=age,id=x["ids"][0])
        else:
            item=packet(s,w,now)
            item.update(action=action,age_s=age,method=op)
            if op=="spawn":
                item.update(task_name=w.rsplit("/",1)[1],fork_turns="none",model="gpt-6.3-astra",reasoning_effort="low")
        out.setdefault(lead,[]).append(item)
    return out

def summary(s,now,hold):
    p=s["v11"].get("parallel",{})
    idle=[k for k,w in s["workers"].items() if w["state"]=="idle" and w.get("enrolled") and k.startswith("/root/")]
    return dict(since=p.get("since"),by_parent={} if hold else assignments(s,now,brief=True),
        reusable_registered=len(idle),started=dict(Counter(e["op"] for e in p.get("history",[]) if "started" in e)),
        pending=len(p.get("leases",{})))

def plan(s,e,now):
    p=track(s,now)
    actor=native(e["actor"])
    need(e["owner"]==s["owner"] and e["version"]==s["version"] and
         e["project"]==s["project"],"wrong scope")
    if e["op"]=="sent11":
        lease=label(e["lease"])
        x=p["leases"][lease]
        w=s["workers"][x["worker"]]
        need(x["parent"]==actor and x["worker"]==e["worker"] and x["phase"]=="reserved"
             and w["state"]=="offered" and w["lease"]==lease and x["head"]==e["id"],"wrong parent or dispatch")
        evidence=label(e["evidence"])
        need(e["native_checked"] is True and not any(r.get("receipt")==evidence for r in
             (*p["history"],*p["leases"].values())),"native receipt missing or already used")
        x.update(sent=now,receipt=evidence,phase="sent")
        return dict(worker=x["worker"],phase="sent")
    need(e["op"]=="parallel_team","unknown event")
    batch=label(e["batch"])
    need(batch not in p["batches"],"duplicate wave; inspect parent inbox")
    requests=e.get("new",[])
    need(isinstance(requests,list),"invalid roster")
    if requests:
        need(e.get("stable") is True and e.get("native_checked") is True and
             label(e["pilot_receipt"]) and e.get("light") is True,"verify native pilot and stability first")
    # Only previously enrolled people can receive automatic follow-ups.
    reuse=replenish(s,now,heads_only=True)
    track(s,now)
    groups=s["v11"]["groups"]
    queues={}
    for r in requests:
        g=label(r["group"])
        par=native(r["parent"])
        name=label(r["name"])
        need(re.fullmatch("[a-z0-9_]+",name) and actor in ("/root",par) and g in groups,
             "foreign request or invalid native name")
        need(par in ("/root",groups[g]["lead"],groups[g]["sublead"]) or
             par in s["v11"]["delegates"].get(g,{}),"unassigned parent")
        w=par+"/"+name
        need(w not in s["workers"] and all(w not in q for q in queues.values()),"reuse existing path")
        queues.setdefault(par,{})[w]=g
    issued=[]
    # Round robin across parents so one lead cannot exhaust all slots.
    while any(queues.values()) and free_slots(s)>0:
        for par,q in queues.items():
            if not q or free_slots(s)<=0:continue
            w=next(iter(q))
            g=q.pop(w)
            job=next((x for x in available(s) if x["spec"]["group"]==g),None)
            if not job:continue
            need(not any(x.get("enrolled") and x["state"]=="idle" and g in allowed(s,k)
                         for k,x in s["workers"].items()),"eligible idle worker")
            k=job["spec"]["id"]
            lease=uuid.uuid4().hex
            job.update(state="reserved",worker=w)
            s["workers"][w]=dict(ids=[k],group=g,lease=lease,state="offered",seen=now)
            p["leases"][lease]=dict(worker=w,parent=par,op="spawn",head=k,at=now,phase="reserved")
            issued.append(w)
    # Distribute ready successors without taking back existing leases.
    crew=[a["worker"] for a in reuse]+issued
    for _ in range(2):
        for w in crew:
            x=next((x for x in available(s) if x["spec"]["group"] in allowed(s,w)),None)
            if x:
                s["workers"][w]["ids"].append(x["spec"]["id"])
                x.update(state="reserved",worker=w)
    result=dict(at=now,offered_reuse=[a["worker"] for a in reuse],reserved_spawn=issued)
    p["batches"][batch]=result
    return dict(result,by_parent=assignments(s,now,None if actor=="/root" else actor))

def before(s,e,now):
    p=track(s,now)
    if e["op"]!="start":return
    x=p["leases"].get(e["lease"])
    if x and x["op"]=="spawn":
        need(x["phase"]=="sent" and x["worker"]==e["worker"],"new child needs native parent receipt first")

def after(s,e,now):
    p=start(s,now)
    if e["op"] in ("start","release"):
        x=p["leases"].pop(e["lease"],None)
        if x:
            key="started" if e["op"]=="start" else "released"
            p["history"].append(dict(x,lease=e["lease"],**{key:now}))
    if e["op"] in ("submit","blocked") and s["workers"][e["worker"]]["state"]=="offered":
        w=s["workers"][e["worker"]]
        if e["worker"].startswith("/root/"):
            track(s,now)["leases"][w["lease"]]["op"]="same_turn"
    if e["op"] in ("submit","blocked") and s["workers"][e["worker"]]["state"]=="running":
        w=s["workers"][e["worker"]]
        p["history"].append(dict(op="same_turn",worker=e["worker"],at=now,head=w["ids"][0],continued=True))

def view(config,who):
    config=config.resolve()
    s=snapshot(config)
    hold=s["paused"] or not admitted(read(config)) or any((p/n).exists()
        for p in (config.parent,config.parent/"nero10-private") for n in ("STOP","PAUSE"))
    return dict(project=s["project"],version=s["version"],owner=s["owner"],hold=hold,
        by_parent={} if hold else assignments(s,time.time(),None if who=="all" else native(who)))
