"""Workload adapter. Defaults to a read-only decision."""
import argparse
import json
import os
import uuid
from pathlib import Path
import re
import subprocess
import sys
import time

if __name__=="__main__" and sys.argv[1:2]==["--native18"]:
    import strategy_worker
    sys.exit(strategy_worker.main(sys.argv[2:]))

if __name__=="__main__" and sys.argv[1:2]==["--batch_lanes"]:
    import batch_lanes
    sys.exit(batch_lanes.main(sys.argv[2:]))

if __name__=="__main__" and sys.argv[1:2]==["--native17"]:
    import repair_worker
    sys.exit(repair_worker.main(sys.argv[2:]))

if __name__=="__main__" and sys.argv[1:2]==["--native16"]:
    import context_worker
    sys.exit(context_worker.main(sys.argv[2:]))

if __name__=="__main__" and sys.argv[1:2]==["--native15"]:
    import writer_api
    sys.exit(writer_api.main(sys.argv[2:]))

if __name__=="__main__" and sys.argv[1:2]==["--native14"]:
    import review_api
    sys.exit(review_api.main(sys.argv[2:]))

# Keep frequent native ledger operations independent of the build toolchain.
if __name__=="__main__" and sys.argv[1:2] in (["--native10"],["--native11"],["--native12"],["--native13"]):
    import native_ledger
    sys.exit(native_ledger.main(sys.argv[2:],strict=13 if sys.argv[1]=="--native13" else sys.argv[1]=="--native12"))

import cluster
import resident
import strategy
from cluster import require, read, sha
import frs
import join
import splitter
import source_index as index
import proof_tools as tools
from proof_worker import Worker, save, templates


def decide(s):
    lo, hi, phase, blockers = frs.assess(s["scores"],s["gates"],
                                         frozen=s.get("frozen","U"),trial=s.get("trial","U"))
    action = "paper"
    if s.get("paused") is False and s.get("whole_scope") is True and lo>=80 and (
            s["gates"]=="YYYYYY" and s.get("frozen")=="Y"):
        action = "downstream"
        if not blockers and s.get("trial_log","").strip():
            actions = [a for a in ("modules","templates","source","batch","dag","routes") if s.get(a)]
            require(len(actions)<=1, "use one workload per review")
            action = actions[0] if actions else "ready"
    return dict(action=action, frs=[lo,hi], phase=phase, blockers=blockers)


def files(s, action):
    if action=="modules":
        return [Path(x) for x in s["modules"].values()]
    if action=="templates":
        names = ["job.json","template.txt"]
        if s.get("models"):
            names.append("short.txt")
        return [Path(x)/n for x in s[action] for n in names]
    if action=="batch":
        return [Path(s[action])/"freeze.json"]
    return [Path(s["join" if action=="downstream" else action])]


def pin(s, action):
    inputs = [(str(p.resolve()),index.digest(p)) for p in files(s,action)]
    return sha(json.dumps([action,inputs,s.get("deps"),s.get("options"),s.get("target"),s.get("dependencies"),s.get("contract"),s["revision"],
                           s["environment"],s["scope"],s["acceptance"],{k:s.get(k) for k in (
                           "proof_trials","resident","sessions","public_only","closure_reviewed",
                           "knowledge_db","jobs","split","cache_salt","models","approved_adapter",
                           "proof_rules","batch_size","model_jobs","repairs","session_turns",
                           "model_timeout_s","reuse_context","answer","adapter","edits","auto_tactics")} ],sort_keys=True).encode())


def host():
    require(sys.platform=="linux" and
            Path("/sys/class/dmi/id/product_name").read_text().strip()=="Google Compute Engine",
            "requires approved GCE Linux guest")


def environment(s,state):
    r=subprocess.run(["lake","env","python3","-c",
        "import os,json,shutil; print(json.dumps([shutil.which('lean'),dict(os.environ)]))"],
        capture_output=True,check=True,timeout=60)
    lean,env=json.loads(r.stdout)
    require(lean and env.get("LEAN_PATH"), "missing Lake environment")
    env["LEAN_PATH"]=os.pathsep.join(str(Path(p).resolve()) for p in env["LEAN_PATH"].split(os.pathsep) if p)
    return lean,env


def graph_of(s,sources):
    graph=s.get("deps")
    if graph is None:
        graph={}
        for name,source in sources.items():
            require("/-" not in source and not re.search(r"(?m)^\s*(?:public|meta)\s+import",source),
                    "provide reviewed deps for complex headers")
            deps=[]
            for line in source.splitlines():
                line=line.partition("--")[0].strip()
                if line.startswith("import "):
                    deps.extend(x for x in line.split()[1:] if x in sources)
            graph[name]=list(dict.fromkeys(deps))
    for name,source in sources.items():
        for line in source.splitlines():
            words=line.partition("--")[0].split()
            if "import" in words:
                for dep in words[words.index("import")+1:]:
                    require(dep not in sources or dep in graph[name], "missing internal import")
    return graph


def execute(w,action,salt):
    s=w.spec
    if action=="modules":
        sources={k:Path(p).read_text(encoding="utf-8-sig") for k,p in s[action].items()}
        graph=graph_of(s,sources)
        sinks=set(graph).difference(d for deps in graph.values() for d in deps)
        save(w.out/"deps.json",graph)
        return w.batch(sources,graph,w.out/"tree",salt,sinks)
    if action=="templates":
        jobs=list(map(Path,s[action]))
        if s.get("models"):
            import flow
            require(not any(s.get(k) for k in ("answer","edits","adapter","auto_tactics")),
                    "choose a single template provider")
            return flow.execute(w,jobs)
        context=s.get("context","short")
        require(context in ("short","full"),"context")
        prompt="\n\n".join(tools.prompt(d,context) for d in jobs)+"\nReturn @@name followed by each proof body on the next line."
        tools.write(w.out/"request.txt",prompt)
        if s.get("answer"):
            response=tools.read(Path(s["answer"]))
        elif s.get("adapter"):
            argv=s["adapter"]
            require(s.get("approved_adapter") is True and isinstance(argv,list) and
                    all(isinstance(x,str) for x in argv) and Path(argv[0]).is_absolute(), "trusted adapter required")
            res=subprocess.run(argv,input=prompt.encode(),stdout=subprocess.PIPE,check=True,timeout=w.timeout)
            response=res.stdout.decode()
        elif s.get("auto_tactics") is True:
            response="".join(f"@@{k}\nby\n  solve | rfl | assumption | simp_all | omega | ring | positivity | fun_prop | aesop\n" for d in jobs for k in tools.job(d)[0]["targets"])
        else:
            return None
        tools.write(w.out/"answer.txt",response)
        return templates(w,jobs,response,[tools.read(Path(x)) for x in s.get("edits",[])])
    if action=="source":
        source=Path(s[action]).read_text(encoding="utf-8-sig")
        split=s.get("split","auto")
        require(split in (True,False,"auto"), "invalid split setting")
        if split is True or (split=="auto" and len(source)>4096 and
                            len(re.findall(r"(?m)^(?:theorem|lemma) ",source))>1):
            try:
                frozen=splitter.freeze(source,w.out/"batch",s.get("options",{}))
            except ValueError:
                if split is True:
                    raise
            else:
                save(w.out/"contract.json",dict(contract=frozen,source=tools.digest(source)))
                return None
        candidate=resident.optimize(w,source)
        ok=w.batch({"Full":candidate},{"Full":[]},w.out/"tree",salt,{"Full"})
        if not ok and candidate!=source:
            w.plans.append(dict(fallback="combined edit failed",tree="original"))
            return w.batch({"Full":source},{"Full":[]},w.out/"original",salt,{"Full"})
        return ok
    spec,tasks,merged=splitter.assemble(Path(s["batch"]),s["contract"])
    require(tasks and "Merged" not in tasks,"invalid task set")
    independent=w.batch(tasks,{k:[] for k in tasks},w.out/"tasks",salt+s["contract"],set())
    full=w.batch({"Merged":merged},{"Merged":[]},w.out/"full",salt,{"Merged"})
    return independent and full


def dispatch(s,out):
    action=decide(s)["action"]
    require(action not in ("paper","ready"),"paper phase, paused, or no work")
    cluster.gate(s,pin(s,action) if action!="dag" else read(s["dag"])["fingerprint"],
                 scale=action!="downstream")
    host()
    out=out.resolve()
    if action=="dag":
        cluster.run(s,Path(s["dag"]).read_bytes(),out)
        return True
    out.mkdir(parents=True,exist_ok=False)
    if action=="downstream":
        check=out/"Probe.lean"
        check.write_bytes(join.render(read(s["join"])).encode())
        subprocess.run([sys.executable,str(Path(join.__file__)),"run",s["join"],str(check),
                        index.digest(check),str(out/"evidence.json")],check=True,timeout=s.get("timeout_s",180))
        require(pin(s,action)==s["fingerprint"],"review changed")
        return True
    if action=="routes":
        import search
        import nero
        graph=nero.load_graph(Path(s["routes"]))
        hits=search.search(graph,s["target"],out/"routes",s.get("timeout_s",30))["hits"]
        require(pin(s,action)==s["fingerprint"],"route inputs changed")
        return bool(hits)
    import fcntl
    state=Path(s["state"]).resolve()
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (state/"lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        start=time.monotonic()
        lean,env=environment(s,state)
        paths=[lean,*s.get("dependencies",[])]
        if not s.get("dependencies") or s.get("closure_reviewed") is not True:
            s=dict(s,complete=True)
        def snapshot():
            return index.signature(paths,state/"index.db")
        generation=state/"generation"
        if not generation.exists() or (state/"pending").exists():
            generation.write_text(uuid.uuid4().hex,encoding="ascii")
        pending=state/"pending"
        pending.write_text(str(out),encoding="utf8")
        before=snapshot()
        salt=tools.digest(json.dumps([before,env["LEAN_PATH"],s["environment"],s.get("cache_salt"),generation.read_text(encoding="ascii"),"v5"]))
        worker=Worker(s,out,state,lean,env)
        bodies=sorted(Path(s["batch"]).glob("*.body")) if action=="batch" else []
        versions=[index.digest(p) for p in bodies]
        ok=False
        try:
            result=execute(worker,action,salt)
            require(before==snapshot() and versions==[index.digest(p) for p in bodies] and
                    pin(s,action)==s["fingerprint"],"inputs changed during probe")
            if result and s.get("knowledge_db"):
                entries=[]
                for r in worker.rows:
                    if r.get("tag")=="main" and r["ok"]:
                        path=Path(r["log"]).with_suffix(".txt")
                        if path.parent.parent.parent.name in ("tree","full","original"):
                            entries.append((r["module"],path.read_text(encoding="utf8")))
                strategy.remember(s,entries)
            pending.unlink()
            ok=result
        finally:
            worker.pool.shutdown()
            hot=sorted((dict(module=r["module"],seconds=r["seconds"],tag=r["tag"])
                        for r in worker.rows if "seconds" in r),key=lambda r:-r["seconds"])[:10]
            save(out/"profile.json",dict(plans=worker.plans,slowest=hot))
            report=dict(probe_ok=ok, full_acceptance_required=True, action=action, salt=salt,
                        wall_seconds=time.monotonic()-start, attempts=worker.rows,
                        failed_attempts=sum(not x["ok"] for x in worker.rows),
                        text_usage=measure(worker.rows,s),model_tokens=worker.spec.get("measured_model_tokens"))
            save(out/"report.json",report)
            print(json.dumps({k:v for k,v in report.items() if k!="attempts"}))
            for row in worker.rows:
                if "first" in row:
                    print(row["module"],row["route"],row["first"],row.get("suggestion",""),row.get("lookup",""))
        return ok


def stream(review,root):
    """One trusted local controller, one output subdirectory per request."""
    host()
    root.mkdir(parents=True,exist_ok=False)
    failed=False
    for n,line in enumerate(sys.stdin):
        if line.strip()=="stop":
            break
        try:
            s=read(review)
            if s.get("paused") is not False:
                break
            # Never accept shell commands or review overrides from the stream.
            require(line.strip()=="run","expected run or stop")
            result=dispatch(s,root/str(n))
            failed |= result is not True
            print(json.dumps(dict(request=n,probe=result)),flush=True)
        except (ValueError,KeyError,OSError,subprocess.SubprocessError) as err:
            failed=True
            print(json.dumps(dict(request=n,error=str(err))),flush=True)
    return int(failed)


def measure(rows, spec):
    texts=[tools.read(Path(r["log"])) for r in rows if r.get("log")]
    compact=[r.get("first","")+" "+r.get("lookup","")+" "+r.get("suggestion","")
             for r in rows if "first" in r]
    data=dict(raw_chars=sum(map(len,texts)),excerpt_chars=sum(map(len,compact)))
    if spec.get("tokenizer"):
        try:
            import tiktoken
            enc=tiktoken.get_encoding(spec["tokenizer"])
            data.update(tokenizer=spec["tokenizer"],
                        raw_tokens=sum(len(enc.encode_ordinary(x)) for x in texts),
                        excerpt_tokens=sum(len(enc.encode_ordinary(x)) for x in compact))
        except Exception as err:
            data["tokenizer_error"]=type(err).__name__
    return data


def main():
    if sys.argv[1:2] in (["--native10"],["--native11"],["--native12"],["--native13"]):
        import native_ledger
        return native_ledger.main(sys.argv[2:],strict=13 if sys.argv[1]=="--native13" else sys.argv[1]=="--native12")
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("review",type=Path)
    group=cli.add_mutually_exclusive_group()
    import queue_cli
    queue_cli.options(group)
    group.add_argument("--dispatch8",type=Path)
    group.add_argument("--serve9",action="store_true")
    group.add_argument("--observe9",action="store_true")
    group.add_argument("--run",type=Path,metavar="NEW_OUTPUT")
    group.add_argument("--worker",type=Path,metavar="NEW_OUTPUT_ROOT")
    group.add_argument("--find")
    group.add_argument("--impact")
    group.add_argument("--log",type=Path)
    cli.add_argument("--to")
    cli.add_argument("--body",action="store_true")
    cli.add_argument("--module")
    cli.add_argument("--budget",type=int,default=900)
    args=cli.parse_args()
    s=read(args.review)
    if args.serve9 or args.observe9:
        import remote_consumer
        host()
        print(json.dumps(remote_consumer.run(args.review,decide,observe_only=args.observe9)))
        return 0
    if args.dispatch8:
        import queue_publisher
        host()
        print(json.dumps(queue_publisher.command(s,read(args.dispatch8),decide)))
        return 0
    if any(v for k,v in vars(args).items() if k.endswith("7")) or (
            "v7" in s and not any((args.worker,args.find,args.impact,args.log,args.run))):
        return queue_cli.run(args,s,decide,host)
    if args.worker:
        return stream(args.review,args.worker)
    if args.find:
        for hit in strategy.hints(s,args.find):
            print(json.dumps(hit,ensure_ascii=False))
        print(index.lookup(s["libraries"],args.find,s["index_db"],args.budget,args.body,args.module))
    elif args.impact:
        print(json.dumps(index.impact(s["deps"],args.impact,args.to)))
    elif args.log:
        log=tools.read(args.log)
        print(tools.route(log,tools.extract(log)),tools.diagnostics(log))
    elif args.run:
        result=dispatch(s,args.run)
        if result is None:
            print("Prepared only. Review the task packet or supply answers.")
            return 2
        if not result:
            return 1
    else:
        decision=decide(s)
        action=decision["action"]
        if action not in ("paper","ready"):
            decision["fingerprint"]=pin(s,action) if action!="dag" else read(s["dag"])["fingerprint"]
        print(json.dumps(decision,ensure_ascii=False))
    return 0


if __name__=="__main__":
    sys.exit(main())
