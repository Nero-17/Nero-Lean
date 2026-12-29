"""NeroLean 11. Native parent control plane. No model, shell or remote launch."""
import collections,hashlib,json,re,sqlite3,time
from pathlib import Path
from graphlib import TopologicalSorter
from native_ledger import need,label,ingest,read,admitted,ready_dep

def native(value):
    need(re.fullmatch(r"/root(?:/[^/\s]+)*",label(value)),"expected original native agent path")
    return value

def install(s,m,now):
    need(all(m[k]==s[k] for k in ("owner","project","version")),"unrelated project, owner or revision")
    host=label(m["host"])
    v=s.setdefault("v11",dict(activated=now,host=host,verifier=native(m["verifier"]),groups={},
                               cases={},grants={},delegates={},children={},parents={},archive=[]))
    need(v["host"]==host and v["verifier"]==m["verifier"],"writer handoff required")
    need(m["groups"],"empty mapping")
    for g,r in m["groups"].items():
        label(g)
        row={k:label(r[k]) for k in ("section","subsection","lead","sublead","author")}
        for k in ("lead","sublead","author"): native(row[k])
        need(v["groups"].setdefault(g,row)==row,"route mutation needs explicit reconciliation")
    return {"activated":v["activated"],"groups":sorted(v["groups"]),"verifier":v["verifier"]}

def route(s,k):
    v=s["v11"]
    g=s["tasks"][k]["spec"]["group"]
    r=v["groups"][g]
    authors=[s["tasks"][k].get("splitter",r["author"])]
    p=k
    while p in v["parents"]:
        p=v["parents"][p]
        authors.append(s["tasks"][p].get("splitter",r["author"]))
    p=authors[0]
    while p in v["delegates"].get(g,{}):
        p=v["delegates"][g][p]
        authors.append(p)
    return list(dict.fromkeys(authors+[r["sublead"],r["lead"],"/root"]))

def candidate(s,k,work,now,evidence):
    v=s["v11"]
    x=s["tasks"][k]
    if x["spec"]["group"] not in v["groups"]:
        return
    record=dict(stage="bind",path=route(s,k),reviews=[],at=now,ref=evidence,worker=x["worker"])
    v["cases"][k]=record
    m=re.fullmatch(r"(.+\.lean)(?:(?:[@#]| SHA256 )([0-9a-fA-F]{12,64}))?",evidence)
    if not m:return
    try:
        path=(work.parent/m[1].replace("\\","/"))
        real=path.resolve(strict=True)
        if not real.is_relative_to(work) or path.is_symlink() or not real.is_file():return
        h=hashlib.sha256(real.read_bytes()).hexdigest()
        if not h.startswith((m[2] or "").lower()):return
        if "ticket" in x and (work.parent/x["ticket"]["output"]).resolve()!=real:return
        record.update(stage="verify",source=real.relative_to(work.parent).as_posix(),sha256=h,module=real.stem)
    except (OSError,ValueError,RuntimeError):
        return

def desk(s):
    v=s["v11"]
    counts=collections.Counter(c["stage"] for c in v["cases"].values())
    heads=collections.Counter(recipient(c,v) for c in v["cases"].values() if c["stage"]!="returned")
    return dict(activated=v["activated"],groups=len(v["groups"]),pool=len(v["grants"]),
                stages=dict(counts),inboxes=dict(heads),verifier=v["verifier"],host=v["host"])

def recipient(c,v):
    if c["stage"]=="verify":return v["verifier"]
    if c["stage"]=="review":return c["path"][len(c["reviews"])]
    if c["stage"]=="repair":return c["worker"]
    return c["path"][0]

def inbox(s,agent):
    v=s["v11"]
    out=[]
    for k,c in v["cases"].items():
        if c["stage"]=="returned":continue
        if recipient(c,v)==agent or (c["stage"]=="repair" and agent==c["path"][0]):
            out.append(dict(id=k,**c))
    return out

def reflect(s,batch,rows,work,now):
    v=s["v11"]
    bysha=collections.defaultdict(list)
    for r in rows:
        need(r["batch"]==batch and type(r["ok"]) is bool and re.fullmatch("[0-9a-f]{64}",r["sha256"]),"invalid receipt")
        bysha[r["sha256"]].append(r)
    changed=[]
    for k,c in v["cases"].items():
        if c["stage"] not in ("verify","bind"):continue
        if c["stage"]=="verify":
            matches=[r for r in bysha[c["sha256"]] if r["module"]==c["module"] and
                     Path(r["source"].replace("\\","/")).as_posix()==c["source"]]
        else:
            # Resolve abbreviated module names only from a unique, signed-by-content manifest entry.
            a=re.fullmatch(r"([A-Za-z0-9_.]+)@([0-9a-fA-F]{12,64})",c["ref"])
            if not a or "ticket" in s["tasks"][k]:continue
            matches=[r for h,part in bysha.items() if h.startswith(a[2].lower()) for r in part
                     if r["module"].endswith(a[1].removesuffix(".lean"))]
        if len(matches)!=1:continue
        r=matches[0]
        src=Path(r["source"].replace("\\","/")).as_posix()
        try:
            path=(work.parent/src).resolve(strict=True)
            if not path.is_relative_to(work):continue
            stale=hashlib.sha256(path.read_bytes()).hexdigest()!=r["sha256"]
            if stale and (r["ok"] or c["stage"]!="verify"):continue
        except (OSError,RuntimeError):continue
        c.update(module=r["module"],sha256=r["sha256"],source=src,receipt=r["receipt"],
                 frozen_batch=r.get("frozen_batch",r.get("source_batch",batch)),source_revised=stale,
                 batch=batch,checked=now,stage="review" if r["ok"] else "repair",error=str(r.get("error") or "")[:512])
        changed.append(dict(id=k,stage=c["stage"],to=recipient(c,v)))
    return dict(batch=batch,matched=changed,rows=len(rows))

def action(s,e,work,now):
    op=e["op"]
    if op=="enable11":return install(s,e["mapping"],now)
    v=s["v11"]
    need(e["owner"]==s["owner"] and e["version"]==s["version"],"wrong owner or version")
    actor=native(e["actor"])
    groups=v["groups"]
    if op=="pool11":
        need(actor=="/root" and e["native_checked"] is True,"only original parent verifies roster")
        for row in e["members"]:
            w=native(row["worker"])
            gs=row["groups"]
            need(w!="/root" and isinstance(gs,list) and gs and all(g in groups for g in gs),"unapproved pool")
            worker=s["workers"].setdefault(w,dict(ids=[],group=gs[0],lease="",state="idle",seen=now))
            need(worker["state"]=="idle" and not worker["ids"] and worker["group"] in gs,"review idle native member first")
            v["grants"][w]=list(dict.fromkeys(gs))
            worker["enrolled"]=True
        return {"authorized":len(v["grants"])}
    if op in ("delegate11","split11"):
        g=e["group"]
        row=groups[g]
        authorized=[row[k] for k in ("lead","sublead","author")]+["/root"]
        delegated=v["delegates"].setdefault(g,{})
        need(actor in authorized or actor in delegated,"undelegated splitter")
        if op=="delegate11":
            child=native(e["child"])
            need(child.startswith(actor+"/") and child not in delegated and child not in authorized,"invalid child")
            delegated[child]=actor
            return dict(child=child,group=g)
        parent=e.get("parent")
        items=e["tasks"]
        need(items and e["reviewed"] is True and label(e["source"]),"unreviewed task")
        keys={label(t["id"]) for t in items}
        need(len(keys)==len(items) and not keys.intersection(s["tasks"]),"duplicate task")
        if parent:
            p=s["tasks"][parent]
            need(p["spec"]["group"]==g and p["state"]=="queued","cannot split active or foreign work")
            p.update(state="composing",splitter=actor)
            v["children"][parent]=sorted(keys)
            for key in keys:v["parents"][key]=parent
        for t in items:
            need(t["group"]==g,"group mismatch")
            for name in ("target","hints","output","acceptance","inputs"):label(t[name])
            need(re.fullmatch(r"work/(?:[\w.-]+/)*[\w.-]+\.lean",t["output"]) and
                 not any(a in (".","..") for a in t["output"].split("/")),"unsafe output")
            need(all(t["output"].casefold()!=x.get("ticket",{}).get("output","").casefold() for x in s["tasks"].values()),"output collision")
        need(len({t["output"].casefold() for t in items})==len(keys),"shared output")
        ingest(s,{"tasks":items},now)
        for t in items:
            x=s["tasks"][t["id"]]
            x.update(source=e["source"],splitter=actor,producer=actor,
                     ticket={n:t[n] for n in ("target","hints","output","acceptance","inputs")})
        tuple(TopologicalSorter({k:x["spec"]["deps"]+v["children"].get(k,[]) for k,x in s["tasks"].items()}).static_order())
        return dict(appended=len(items),parent=parent,group=g)
    if op=="collect11":
        need(actor in (v["verifier"],"/root") and e["host"]==v["host"],"wrong verifier or host")
        return reflect(s,e["batch"],e["_rows"],work,now)
    k=label(e["id"])
    x=s["tasks"][k]
    if op=="compose11":
        need(x["state"]=="composing" and actor==x["splitter"],"wrong integrator")
        need(all(v["cases"][child]["stage"]=="returned" for child in v["children"][k]),"children not returned")
        need(all(ready_dep(s,d) for d in x["spec"]["deps"]),"predecessor missing")
        ref=label(e["evidence"])
        need(ref not in s["refs"],"duplicate receipt")
        x.update(worker=actor,state="delivered",at=now,evidence=ref)
        s["refs"][ref]=k
        candidate(s,k,work,now,ref)
        need(v["cases"][k]["stage"]=="verify","composition file required")
        return dict(id=k,stage="verify")
    c=v["cases"].get(k)
    if op=="bind11":
        need(s["refs"].get(e["evidence"],k)==k,"another task owns this reference")
        need(x["state"]=="delivered" and (not c or c["stage"] in ("bind","repair")),"not eligible")
        need(actor in (x["worker"],route(s,k)[0],"/root"),"wrong author")
        ref=label(e["evidence"])
        if c:
            v["archive"].append(dict(id=k,**c))
        candidate(s,k,work,now,ref)
        new=v["cases"][k]
        need(new["stage"]=="verify" and (not c or c.get("sha256")!=new["sha256"]),"need fresh source")
        s["refs"][ref]=k
        return dict(id=k,stage="verify")
    if op=="return11":
        need(c and c["stage"]=="review" and recipient(c,v)==actor,"wrong return order")
        need(e["sha256"]==c["sha256"] and label(e["evidence"]),"wrong revision")
        path=(work.parent/c["source"]).resolve(strict=True)
        need(path.is_relative_to(work) and hashlib.sha256(path.read_bytes()).hexdigest()==c["sha256"],"stale source")
        c["reviews"].append(dict(actor=actor,evidence=e["evidence"],at=now))
        if len(c["reviews"])==len(c["path"]):c.update(stage="returned",returned=now)
        return dict(id=k,stage=c["stage"],to=recipient(c,v) if c["stage"]=="review" else None)
    raise ValueError("unknown v11 operation")

def snapshot(config):
    path=Path(config).resolve()
    db=path.parent/"nero10-private"/"state.sqlite3"
    need(not db.is_symlink() and not db.parent.is_symlink(),"linked ledger")
    con=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=2)
    try:
        s=json.loads(con.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
    finally:
        con.close()
    conf=read(path)
    need((s["project"],s["version"])==(conf["project"],conf["version"]),"wrong project")
    return s

def batches(config,one=None,state=None):
    s=state or snapshot(config)
    v=s["v11"]
    work=config.resolve().parent
    if one:
        names=[one]
    else:
        if not any(c["stage"] in ("verify","bind") for c in v["cases"].values()):return []
        if s.get("receipt_format",s["project"])=="WAVE":
            paths=work.glob("status*logs.tgz.read")
            pat=r"status(\d+)logs\.tgz\.read"
        elif s.get("receipt_format",s["project"])=="QUEUE":
            paths=(work/"queue").glob("batchNativeReady*logs")
            pat=r"(batchNativeReady\d+)logs"
        else:raise ValueError("no project receipt adapter")
        found=sorted((p.stat().st_mtime_ns,m[1]) for p in paths if (m:=re.fullmatch(pat,p.name)))
        names=[k for _,k in found[-6:]]
    return [dict(op="collect11",owner=s["owner"],version=s["version"],actor=v["verifier"],host=v["host"],batch=k) for k in names]

def prefetch(config,now):
    """An existing native event can harvest downloaded receipts without another agent or timer."""
    try:
        if not (config.parent/"v11-map.json").is_file():return None
        s=snapshot(config)
        v=s.get("v11")
        if not v or s["paused"] or now-v.get("last_scan",0)<30 or not admitted(read(config)):return None
        if any((p/n).exists() for p in (config.parent,config.parent/"nero10-private") for n in ("STOP","PAUSE")):return None
        from batch_receipts import collect
        jobs=batches(config,state=s)
        if not jobs:return None
        scope=(s["project"],s["version"],s["owner"],v["host"],v["activated"])
        return scope,[(e["batch"],collect(config.parent,s["project"],e["batch"])) for e in jobs]
    except (OSError,ValueError,sqlite3.Error,KeyError,TypeError):
        return None

def consume(s,work,prefetched,now):
    scope,results=prefetched
    v=s["v11"]
    if scope!=(s["project"],s["version"],s["owner"],v["host"],v["activated"]):return []
    if now-v.get("last_scan",0)<30:return []
    v["last_scan"]=now
    v["observed"]={k:len(rows) for k,rows in results}
    return [item for k,rows in results for item in reflect(s,k,rows,work,now)["matched"]]
