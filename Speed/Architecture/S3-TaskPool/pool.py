"""Private trusted CLI. Caller must authenticate native IDs, freeze and deduplicate
against the official ledger before feed. No Lean execution or official writes."""
import sys,os,json,sqlite3,time,hashlib,secrets,collections,stat
from pathlib import Path

def check(v,msg="invalid request"):
    if not v: raise ValueError(msg)
def name(v):
    check(isinstance(v,str) and v.strip() and v==v.strip())
    return v
def digest(p):
    f=Path(name(p))
    check(f.is_absolute() and f.is_file() and not f.is_symlink(),"absolute regular file required")
    with f.open("rb") as h:
        a=os.fstat(h.fileno())
        check(a.st_size>0 and stat.S_ISREG(a.st_mode))
        d=hashlib.sha256()
        for b in iter(lambda:h.read(1048576),b""): d.update(b)
        z=f.stat()
        check((a.st_ino,a.st_dev,a.st_size,a.st_mtime_ns)==(z.st_ino,z.st_dev,z.st_size,z.st_mtime_ns),"file changed")
        return d.hexdigest()
def enc(o): return json.dumps(o,sort_keys=True,separators=(",",":"),allow_nan=False)
def run(root,op,q):
    os.umask(0o077)
    r=Path(root)
    if op=="init": r.mkdir(mode=0o700,parents=True,exist_ok=True)
    check(r.is_dir() and not r.is_symlink() and r.stat().st_uid==os.getuid() and not r.stat().st_mode&0o077,"private root required (0700)")
    f=r/"pool.sqlite3"
    check(not f.is_symlink() and (op=="init" or f.is_file()),"not initialized")
    c=sqlite3.connect(f,timeout=30,isolation_level=None)
    try:
        c.execute("begin immediate")
        if op=="init":
            c.execute("create table if not exists pool(id integer primary key,data text)")
            c.execute("create table if not exists log(ts real,action text,request text,result text)")
            c.execute("create table if not exists replay(k text primary key,req text,res text)")
        row=c.execute("select data from pool where id=1").fetchone()
        s=json.loads(row[0]) if row else {}
        check(s or op=="init","not initialized")
        if s and op not in ("status","stop"):
            check(q.get("plan_sha256")==s["cfg"]["plan_sha256"],"frozen plan changed")
        if s and any(os.path.lexists(r/p) for p in (".lanes-stop",".nero14-stop",".pool-stop")) and not s["stopped"]:
            s["stopped"]=True
            c.execute("update pool set data=? where id=1",(enc(s),))
            c.execute("insert into log values(?,?,?,?)",(time.time(),"external_stop","{}","{}"))
            c.commit()
            c.execute("begin immediate")
            s=json.loads(c.execute("select data from pool where id=1").fetchone()[0])
        k=q.get("request_id")
        if k is not None: k=op+":"+name(k)
        elif op in ("submit","finish","confirm"): k=op+":"+name(q["lease"])
        if k:
            hit=c.execute("select req,res from replay where k=?",(k,)).fetchone()
            if hit:
                check(enc(q)==hit[0],"conflicting replay")
                check(not s["stopped"] or op in ("stop","finish","confirm"),"stopped")
                old=json.loads(hit[1])
                for item in (old,old.get("next")):
                    if item and item.get("task") and item.get("lease"):
                        check(s["tasks"][item["task"]["id"]].get("lease")==item["lease"],"expired replay")
                return old
        if op=="resume": q=dict(q,pool_root=str(r))
        ans={"ok":True,**dispatch(s,op,q)}
        if op!="status":
            c.execute("insert or replace into pool values(1,?)",(enc(s),))
            c.execute("insert into log values(?,?,?,?)",(time.time(),op,enc(q),enc(ans)))
            if k: c.execute("insert into replay values(?,?,?)",(k,enc(q),enc(ans)))
        c.commit()
        return ans
    finally: c.close()
def dispatch(s,op,q):
    now=time.time()
    if op=="init":
        cfg={i:name(q[i]) for i in ("project","version","manager_id","merger_id","plan_sha256")}
        check(cfg["manager_id"]!=cfg["merger_id"])
        for i,n in (("workers",1),("slots",1)):
            cfg[i]=q.get(i,n)
            check(type(cfg[i])==int and 1<=cfg[i]<=2000)
        if s: check(cfg==s["cfg"],"configuration conflict")
        else: s.update(cfg=cfg,actors={},tasks={},stopped=False)
        return cfg
    cfg=s["cfg"]
    actors=s["actors"]
    tasks=s["tasks"]
    manager=cfg["manager_id"]
    merger=cfg["merger_id"]
    a=q.get("actor_id")
    m=q.get("manager_id")
    def role(i): return actors.get(i,{}).get("role")
    def rows(*states): return [t for t in tasks.values() if t["state"] in states]
    def setstate(t,state,**kw): t.update(state=state,updated=now,**kw)
    def info(t): return {k:t.get(k) for k in ("id","state","actor","slot","updated","lease","source","sha256","receipt","receipt_sha256","reason")}
    if op=="status":
        return dict(**cfg,stopped=s["stopped"],counts=dict(collections.Counter(t["state"] for t in tasks.values())),actors=dict(collections.Counter(x["role"] for x in actors.values())),active=[info(t) for t in rows("claimed","running","verifying","merging","isolated")],**({"tasks":[info(t) for t in tasks.values()]} if q.get("detail") else {}))
    if op=="stop":
        check(m==manager)
        s["stopped"]=True
        return dict(stopped=True)
    if op=="resume":
        check(m==manager and s["stopped"] and q.get("authorized") is True,"explicit recovery required")
        check(not any(os.path.lexists(Path(q["pool_root"])/n) for n in (".lanes-stop",".nero14-stop",".pool-stop")),"stop marker")
        check(digest(q["evidence"])==q["evidence_sha256"],"reconciliation required")
        s["stopped"]=False
        return dict(stopped=False)
    if op in ("feed","enroll","claim","start","take","receive","retry"): check(not s["stopped"],"stopped")
    if op=="enroll":
        check(m==manager or role(m)=="leader")
        n=len(actors)
        for x in q["actors"]:
            i,p,j=name(x["id"]),name(x["path"]),x["role"]
            check(i not in (manager,merger) and j in ("leader","solver","verifier"))
            check(p.startswith("/") and all(v not in ("",".","..") for v in p[1:].split("/")))
            check(m==manager or (j!="leader" and p.startswith(actors[m]["path"]+"/")))
            check(i not in actors or actors[i]==x,"actor conflict")
            check(all(y["path"]!=p or i==y["id"] for y in actors.values()),"path conflict")
            actors[i]=x
        check(sum(x["role"]=="verifier" for x in actors.values())<=1,"unique verifier required")
        for x in actors.values():
            for y in actors.values():
                if y["path"].startswith(x["path"]+"/"):check(x["role"]=="leader","production actor cannot manage")
        return dict(added=len(actors)-n)
    if op=="feed":
        check(m==manager)
        n=len(tasks)
        mods={t["task"]["module"]:i for i,t in tasks.items()}
        for x in q["tasks"]:
            i,u=name(x["id"]),name(x["module"])
            check(isinstance(x["packet"],(str,dict)) and x["packet"] not in ("",None))
            check(i not in tasks or tasks[i]["task"]==x,"task conflict")
            check(mods.get(u,i)==i,"module conflict")
            check(type(x.get("priority",0)) in (int,float))
            mods[u]=i
            tasks.setdefault(i,dict(id=i,task=x,state="ready",updated=now,seq=len(tasks)))
        from graphlib import TopologicalSorter
        graph={i:t["task"].get("deps",[]) for i,t in tasks.items()}
        check(all(d in tasks for ds in graph.values() for d in ds),"unknown predecessor")
        TopologicalSorter(graph).prepare()
        return dict(added=len(tasks)-n)
    def claim(i,g,pref):
        check(role(a)=="solver")
        held=[t for t in rows("claimed","running","isolated") if t.get("actor")==a]
        if held:
            t=held[0]
            check(t["state"]!="isolated" and (not i or i==t["id"]) and (g is None or g==t["task"].get("group")),"already assigned")
        else:
            ts=[t for t in rows("ready") if all(tasks[d]["state"]=="confirmed" for d in t["task"].get("deps",[])) and t.get("repair_actor",a)==a and (i is None or t["id"]==i) and (g is None or t["task"].get("group")==g)]
            if not ts or len(rows("claimed","running"))>=cfg["workers"]:return dict(task=None)
            t=min(ts,key=lambda t:(-t["task"].get("priority",0),pref is not None and t["task"].get("group")!=pref,t["seq"]))
            setstate(t,"claimed",actor=a,lease=secrets.token_hex(24),group=g,prefer_group=pref)
        return dict(task=t["task"],lease=t["lease"],state=t["state"],previous_sha=t.get("previous_sha"))
    if op=="claim":return claim(q.get("task"),q.get("group"),q.get("prefer_group"))
    if op in ("take","receive"):
        if op=="take":
            check(role(a)=="verifier")
            used={t["slot"] for t in rows("verifying","isolated") if t.get("slot")}
            slot=next((j for j in range(1,cfg["slots"]+1) if j not in used),None)
            if slot is None:return dict(task=None)
            ts=rows("queued")
        else:
            check(a==merger)
            if rows("merging") or any(t.get("actor")==a for t in rows("isolated")):return dict(task=None)
            slot=None
            ts=rows("pending_merge")
        for t in sorted(ts,key=lambda x:x["updated"]):
            try:
                check(digest(t["source"])==t["sha256"],"source drift")
                if op=="receive":check(digest(t["receipt"])==t["receipt_sha256"] and digest(t["raw"])==t["raw_sha256"],"receipt drift")
                break
            except (OSError,ValueError) as err:
                setstate(t,"isolated",reason=str(err),before=t["state"],actor=None)
        else:return dict(task=None)
        setstate(t,"verifying" if slot else "merging",actor=a,slot=slot,lease=secrets.token_hex(24))
        return dict(task=t["task"],**info(t))
    if op=="classify":
        check(m==manager and q["kind"]=="math")
        t=tasks[q["task"]]
        check(t["state"]=="isolated" and t.get("before")=="verifying" and t.get("reason")=="review" and t["lease"]==q["lease"])
        check(digest(t["receipt"])==t["receipt_sha256"]==q["receipt_sha256"])
        setstate(t,"failed",reason=name(q["reason"]))
        return info(t)
    if op=="review":
        check(m==manager and not s["stopped"])
        t=tasks[q["task"]]
        check(t["state"]=="pending_review" and t["lease"]==q["lease"] and q["accepted"] is True)
        check(digest(t["receipt"])==t["receipt_sha256"]==q["receipt_sha256"] and digest(t["raw"])==t["raw_sha256"] and digest(t["source"])==t["sha256"])
        setstate(t,"pending_merge",reviewed_by=m)
        return info(t)
    if op in ("isolate","reconcile","retry"):
        check(m==manager)
        t=tasks[q["task"]]
        check(q.get("lease")==t.get("lease"),"stale lease")
        if op=="isolate":
            check(t["state"] in ("claimed","running","verifying","merging","queued","pending_review","pending_merge"))
            setstate(t,"isolated",reason=name(q["reason"]),before=t["state"])
        else:
            check(q.get("released") is True and digest(q["evidence"])==q["evidence_sha256"])
            if op=="retry":
                check(t["state"]=="failed")
                t.update(previous_sha=t["sha256"],repair_actor=t["author"])
            else:check(t["state"]=="isolated")
            target={"claimed":"ready","running":"ready","queued":"queued","verifying":"queued","merging":"pending_merge","pending_review":"queued","pending_merge":"queued","failed":"ready"}[t.get("before",t["state"]) if op!="retry" else "failed"]
            setstate(t,target,actor=None,slot=None,lease=None,reason=None)
            if target=="ready":
                for key in ("source","sha256","receipt","receipt_sha256"):t.pop(key,None)
        return info(t)
    t=next((t for t in tasks.values() if t.get("lease")==name(q["lease"]) and t.get("actor")==name(a)),None)
    check(t,"invalid lease")
    if op=="heartbeat":
        check(t["state"] in ("running","verifying","merging"))
        t["updated"]=now
    elif op=="start":
        check(t["state"] in ("claimed","running"))
        setstate(t,"running")
    elif op=="submit":
        check(t["state"]=="running")
        h=digest(q["source"])
        check(q.get("sha256",h)==h,"wrong digest")
        if t.get("previous_sha"):check(q.get("previous_sha")==t["previous_sha"] and h!=t["previous_sha"],"wrong previous_sha")
        setstate(t,"queued",source=q["source"],sha256=h,author=a)
        return {**info(t),"next":claim(None,t["group"],t.get("prefer_group")) if q.get("next",True) is True and not s["stopped"] else None}
    elif op=="finish":
        check(t["state"]=="verifying" and type(q["passed"])==bool)
        check(q["sha256"]==t["sha256"]==digest(t["source"]),"source drift")
        h=digest(q["receipt"])
        check(q.get("receipt_sha256",h)==h)
        result=json.loads(Path(q["receipt"]).read_bytes())
        check(all(result.get(k)==v for k,v in dict(actor_id=a,lease=t["lease"],sha256=t["sha256"],slot=t["slot"],queued_source=t["source"]).items()) and result.get("passed") is q["passed"],"receipt mismatch")
        if q["passed"]:
            raw=result["raw_receipt"]
            rh=digest(raw)
            check(not os.path.samefile(raw,q["receipt"]))
            base=json.loads(Path(raw).read_bytes())
            for v in (result,base):
                check(v["ok"] is True and v["declaration_verified"] is True and v["verification_scope"]=="declaration_axioms" and v["actual_sha256"]==t["sha256"])
                check([x["stage"] for x in v["steps"]]==["compile","audit"] and all(x["rc"]==0 for x in v["steps"]))
            check(result["task"]==t["id"] and result["steps"]==base["steps"] and digest(result["source"])==t["sha256"])
            check(base["task"]==t["id"] and base["module"]==t["task"]["module"] and base["version"]==cfg["version"] and base["sha256"]==t["sha256"] and base["status"]=="passed","wrong receipt")
            check(all(result[k]==base[k] for k in ("task","module","version","sha256","source","status","targets","frozen_types","witnesses","axioms")),"inconsistent audit")
            check(all(base[k]==t["task"][k] for k in ("targets","frozen_types","witnesses")),"frozen contract drift")
            check(base["targets"] and set(base["targets"])==set(base["axioms"])==set(base["frozen_types"]) and all(set(v)<={"propext","Classical.choice","Quot.sound"} for v in base["axioms"].values()),"axioms")
            t.update(raw=raw,raw_sha256=rh)
        else:check(q.get("kind","review")==result.get("kind","review"))
        state="pending_review" if q["passed"] else ("failed" if q.get("kind")=="math" else "isolated")
        setstate(t,state,receipt=q["receipt"],receipt_sha256=h,verifier=a,before="verifying",reason=q.get("kind"),slot=None,actor=None)
    elif op=="confirm":
        check(a==merger and t["state"]=="merging")
        check(digest(t["source"])==t["sha256"] and digest(t["receipt"])==t["receipt_sha256"] and digest(t["raw"])==t["raw_sha256"])
        f=q["official_receipt"]
        check(digest(f)==q["official_sha256"] and not os.path.samefile(f,t["receipt"]))
        data=json.loads(Path(f).read_bytes())
        check(all(data.get(k)==v for k,v in dict(project=cfg["project"],version=cfg["version"],task=t["id"],module=t["task"]["module"],sha256=t["sha256"],accepted=True).items()))
        setstate(t,"confirmed",official_receipt=f,official_sha256=q["official_sha256"])
    else: raise ValueError("unknown action")
    return info(t)
if __name__=="__main__":
    try:print(enc(run(sys.argv[1],sys.argv[2],json.loads(sys.stdin.read() or "{}"))))
    except Exception as e:
        print(enc(dict(ok=False,error=str(e))))
        sys.exit(1)
