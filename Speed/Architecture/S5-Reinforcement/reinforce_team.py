"""Native13. All changes use the existing native ledger transaction."""
from native_ledger import need,label
import org_ledger

def identity(s,e):
    who=org_ledger.scope(s,e)
    active=s.get("v12",{}).get("active",{"/root":s["owner"]})
    need(who in active and active[who]==label(e["actor_id"]),"wrong native identity")
    return who

def guard(s,e):
    op=e["op"]
    ids=set(s["v13_partition"]["isolated"])
    if op in ("start","sent11","claim","return11","assist12","unblock12"):
        keys=set(s["workers"].get(e.get("worker"),{}).get("ids",[]))
        keys.update(e.get(f) for f in ("id","target","helper") if isinstance(e.get(f),str))
        need(not keys.intersection(ids),"isolated task must be reconciled")
    if op in ("scale","wave12","pool12"):
        identity(s,e)

def action(s,e,now,conf):
    op=e["op"]
    who=identity(s,e)
    if op in ("grantborrow13","borrow13"):
        return borrow(s,e,now,who)
    if op=="repair13":
        return repair(s,e,now,who)
    if op=="wave13":
        need("v13" in s,"activate v13 first")
        import redistribute
        return redistribute.reserve(s,e,now)
    need(who=="/root","root only")
    if op=="revokeborrow13":
        old=s["v13"].get("borrow")
        need(old and not old.get("lease") and old["trial"]["approval"]==label(e["approval"]) and label(e["evidence"]),"missing grant or already reserved")
        s["v13"]["history"].append(dict(op=op,at=now,grant=old,evidence=e["evidence"]))
        del s["v13"]["borrow"]
        return dict(revoked=e["approval"])
    if op=="tick13":
        import team_monitor
        need("v13" in s,"activate v13 first")
        return team_monitor.tick(s,dict(conf,supply_owner=s["v13"].get("supply_owner","/root")),e,now)
    need(op in ("enable13","reconcile13"),"unknown v13 event")
    import partitions
    need(e.get("scope_known") is True and isinstance(e["conflicts"],list),"review conflict scope")
    if "v12" not in s:
        need(op=="enable13","activate v13 first")
        m=e["mapping"]
        need(e["writer"]==m["verifier"],"wrong writer")
        if "v11" in s:
            partitions.install13(s,dict(m,scope_known=True,conflicts=e["conflicts"],legacy_outputs=e.get("legacy_outputs",{})),now)
        else:
            org_ledger.install(s,m,now)
    prev=set(s.get("v13_partition",{}).get("isolated",[]))
    if op=="reconcile13":
        need("v13" in s and e.get("old_writer_stopped") is True and label(e["evidence"]),"reconcile writer first")
        cleared=set(e["cleared"])
        need(cleared<=prev and not any(cleared.intersection(w["ids"]) for w in s["workers"].values()),"unresolved lease")
        for k in sorted(cleared):
            if k in s["v12"]["cards"] and s["tasks"][k]["state"]=="blocked":
                org_ledger.action(s,dict(e,op="unblock12",id=k,writer_stopped=True),now)
        prev-=cleared
    reasons=s.get("v13_partition",{}).get("reasons",{})
    prev={k for k in prev if any(not r.startswith("dependency ") for r in reasons.get(k,["explicit"]))}
    result=partitions.repartition13(s,now=now,conflicts=sorted(prev.union(e["conflicts"])),scope_known=True,
        writer=e["writer"],expected_writer=s["v11"]["verifier"],legacy_outputs=e.get("legacy_outputs",{}))
    need(prev<=set(result["isolated"]),"cannot drop prior isolation")
    s["v13_partition"]=result
    v=s.setdefault("v13",dict(since=now,history=[]))
    if "supply_owner" in e:
        need(e["supply_owner"] in s["v12"]["active"],"inactive supply manager")
        v["supply_owner"]=e["supply_owner"]
    v["history"].append(dict(op=op,at=now,isolated=result["isolated"],evidence=e.get("evidence"),cleared=e.get("cleared",[])))
    return result

def dashboard(s,hold):
    import redistribute
    return dict(partition=s["v13_partition"],since=s["v13"]["since"],monitor=s.get("team_monitor",{}),
                preview={} if hold else redistribute.preview(s))

def borrow(s,e,now,who):
    import redistribute,parallel_team,handoff_api,native_ledger,uuid
    need("v13" in s,"activate v13 first")
    _,room=redistribute.gate(s,e)
    v=s["v12"]
    k=label(e["id"])
    w=label(e["worker"])
    parent=parallel_team.parent(w)
    g=label(e["review_group"])
    grant=e["op"]=="grantborrow13"
    need(who==("/root" if grant else parent),"wrong authorizing parent")
    need(k in v["cards"] and k in s["v13_partition"]["retained"] and
         k not in s["v13_partition"]["isolated"],"outside retained map")
    c=v["cards"][k]
    x=s["tasks"][k]
    need(c.get("kind","proof") in ("proof","support") and c["group"]==g and
         g in v["pool_scope"] and g not in v["active"] and
         x["splitter"]==g and handoff_api.route(s,k)[0]==g and
         x["spec"]==native_ledger.spec(c) and all(x["ticket"][f]==c[f] for f in org_ledger.FIELDS),
         "unapproved or changed review route")
    need(parent in v["active"] and parent in v["pool_scope"] and
         e["parent_id"]==v["active"][parent],"inactive or changed original parent")
    need(w in v["roster"] and v["roster"][w]==label(e["native_id"]) and
         org_ledger.worker(s,w)==w and e.get("reuse_checked") is True,"unverified registered leaf")
    need(e.get("shared_reviewed") is True and label(e["approval"]),"reviewed shared scope required")
    trial=dict(id=k,worker=w,native_id=e["native_id"],parent=parent,parent_id=e["parent_id"],
               review_group=g,approval=e["approval"],map_digest=v["digest"],review_path=handoff_api.route(s,k))
    old=s["v13"].get("borrow")
    need((old is None or (not old.get("lease") and now>old["expires"] and old["trial"]["approval"]!=trial["approval"])) if grant else old and old["trial"]==trial and not old.get("lease") and now<=old["expires"],
         "pilot missing, altered or already reserved")
    member=s["workers"][w]
    leases=s["v11"].get("parallel",{}).get("leases",{})
    need(not any(y.get("worker")==w and y.get("state") in ("reserved","running") for y in s["tasks"].values()),"writer still assigned")
    need(member["group"]==parent and member.get("enrolled") and member["state"]=="idle" and
         not member["ids"] and not any(z["worker"]==w or z["head"]==k for z in leases.values()) and
         not any(z.get("reuse_leaf")==w for z in v["pending"].values()) and
         not any(k in other["ids"] for other in s["workers"].values()),"no reusable idle leaf")
    need(x["state"]=="queued" and not x.get("worker") and k not in s["v11"]["cases"] and
         all(native_ledger.ready_dep(s,d) for d in x["spec"]["deps"]),"task occupied or predecessors unsigned")
    need(native_ledger.free_slots(s)>0 and not native_ledger.available(s),"stage full or active work available")
    p=g
    while p not in v["active"]:
        if p not in v["pending"]:room-=1
        p=v["managers"][p]
    need(room>=0,"insufficient room for original review path")
    if grant:
        used=s["v13"].setdefault("borrow_approvals",[])
        need(e["approval"] not in used,"spent approval")
        used.append(e["approval"])
        if old:s["v13"]["history"].append(dict(op="expired",at=now,grant=old))
        s["v13"]["borrow"]=dict(trial=trial,approved_at=now,expires=now+60,evidence=e["evidence"])
        return dict(approved=trial)
    need(old["evidence"]!=e["evidence"],"distinct parent receipt required")
    lease=uuid.uuid4().hex
    x.update(state="reserved",worker=w)
    member.update(ids=[k],lease=lease,state="offered",seen=now)
    parallel_team.start(s,now)["leases"][lease]=dict(worker=w,parent=parent,op="reuse",head=k,
        at=now,phase="reserved",wave12="borrow13-"+lease)
    old.update(lease=lease,at=now,parent_receipt=e["evidence"])
    return dict(native_ledger.packet(s,w,now),review_path=trial["review_path"],method="reuse",parent=parent)

def repair(s,e,now,who):
    """Add reviewed independent support, preserving every old isolation and route."""
    import native_ledger,handoff_api,partitions
    need("v13" in s,"activate v13 first")
    v=s["v12"]
    k=label(e["id"])
    partition=s["v13_partition"]
    need(k in partition["isolated"] and k in v["cards"],"only an existing isolated card")
    c=v["cards"][k]
    g=c["group"]
    x=s["tasks"][k]
    need(who in ("/root",g) and g in v["pool_scope"] and x["splitter"]==g and
         x["spec"]==native_ledger.spec(c) and all(x["ticket"][f]==c[f] for f in org_ledger.FIELDS) and
         e.get("parent_target")==c["target"],"wrong original interface or manager")
    need(all(e.get(f) is True for f in ("reviewed","no_isolated_inputs","independent_outputs","same_interface","repair_only")) and
         label(e["review_receipt"])!=label(e["evidence"]),"separate review receipt required")
    need(not any(h.get("review_receipt")==e["review_receipt"] for h in s["v13"]["history"]),"review receipt already used")
    rows=e["tasks"]
    need(isinstance(rows,list) and rows,"missing support")
    frozen=s.get("v13_frozen_isolated",{})
    outputs={partitions.path(t["output"]) for t in [*v["cards"].values(),*frozen.values()]}
    outputs.update(partitions.path(o) for o in s.get("v13_legacy_outputs",{}).values())
    outputs.update(partitions.path(a["source"]) for a in s["v11"]["cases"].values() if a.get("source"))
    targets={t["target"] for t in frozen.values()}
    blocked=[v["cards"].get(i,frozen.get(i)) for i in partition["isolated"]]
    sources=[r["output"].casefold() for r in blocked if r]
    for r in rows:
        need(set(r)<=set(org_ledger.FIELDS)|{"id","kind","deps","task","seconds","priority","slow","source","group"} and
             r.get("source",c["source"])==c["source"] and r.get("group",g)==g and
             r.get("kind")=="support" and r.get("deps")==[] and r["id"] not in frozen and
             partitions.path(r["output"]) not in outputs and r["target"] not in targets,
             "support must be independent and preserve original ownership")
        text=label(r["inputs"]).replace(chr(92),"/").casefold()
        need(not any(p in text for p in sources),"isolated input path")
    answer=org_ledger.action(s,dict(e,op="assist12"),now)
    keys=[r["id"] for r in rows]
    check=partitions.partitions(s,list(partition["isolated"]),scope_known=True,
        writer=s["v11"]["verifier"],expected_writer=s["v11"]["verifier"],
        legacy_outputs=s.get("v13_legacy_outputs",{}))
    need(set(keys)<=set(check["retained"]) and all(handoff_api.route(s,i)==handoff_api.route(s,k) for i in keys),
         "conflicting support or changed review route")
    partition["retained"]=sorted(set(partition["retained"]).union(keys))
    s["v13"]["history"].append(dict(op="repair13",at=now,actor=who,actor_id=e["actor_id"],
       parent=k,ids=keys,review_receipt=e["review_receipt"],evidence=e["evidence"],map_digest=v["digest"],
       cards_sha256=native_ledger.digest(rows)))
    return dict(answer,ids=keys,review_path=handoff_api.route(s,k),parent_isolated=True)
