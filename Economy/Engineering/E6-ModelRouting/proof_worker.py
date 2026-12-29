"""NeroLean 5 private probe worker. No formal acceptance flags."""
from concurrent.futures import ThreadPoolExecutor
from graphlib import TopologicalSorter
from pathlib import Path
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time

import strategy
import proof_tools as tools
import source_index as index
from cluster import require, sha, read


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def limit(base, previous):
    return max(base, min(240, math.ceil(previous*1.35+8))) if previous else base


def invoke(cmd, cwd, env, timeout):
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, timeout=timeout, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout.decode("utf8", "replace")
    except subprocess.TimeoutExpired as e:
        return 124, (e.stdout or b"").decode("utf8", "replace")+"\nTIMEOUT"


def candidates(source, diag, log, shape=None, line=None):
    corrected = tools.repair({"body":source}, log)["body"]
    if corrected != source:
        yield "rules", corrected
    flag = "backward.isDefEq.respectTransparency false"
    if source.count(flag)==1:
        yield "respect", source.replace(flag, flag[:-5]+"true")
    n = line or (diag and diag[0])
    if n:
        for kind, func, arg in (("elim",tools.convert,True),("forward",tools.generate,shape)):
            if not arg:
                continue
            try:
                yield kind, "".join(func(source,n,arg))
            except (IndexError, ValueError):
                pass


def trace(source):
    result = []
    for i, row in enumerate(source.splitlines(),1):
        if re.match(r"^  (obtain|refine|letI|intro|exact|have|rcases|apply|constructor|simpa|simp|rw|use|cases)\b",row):
            result.append(f'  run_tac do dbg_trace "LP_TACTIC {i}"')
        result.append(row)
    return "\n".join(result)+"\n"


class Worker:
    def __init__(self, spec, out, state, lean, env, runner=invoke):
        self.spec, self.out, self.state = spec, out, state
        self.lean, self.env, self.runner = lean, env, runner
        self.db = state/"history.db"
        self.jobs = spec.get("jobs", 4)
        self.timeout = spec.get("timeout_s", 90)
        require(type(self.jobs) is int and 1<=self.jobs<=256 and
                type(self.timeout) is int and 1<=self.timeout<=86400, "bad limits")
        self.pool = ThreadPoolExecutor(max_workers=self.jobs)
        self.rows = []
        self.plans = []

    def check(self, folder, name, source, seconds=None, flags=(), axioms=None, tag="main"):
        file = Path(*name.split(".")).with_suffix(".lean")
        path = folder/file
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(source, encoding="utf8")
        logdir = folder/("_logs/"+name)
        logdir.mkdir(parents=True, exist_ok=True)
        (logdir/(tag+".txt")).write_text(source, encoding="utf8")
        env = dict(self.env, LEAN_PATH=str(folder)+os.pathsep+self.env["LEAN_PATH"])
        cmd = [self.lean, "-j1", *flags, "-o", str(file.with_suffix(".olean")), str(file)]
        artifact=path.with_suffix(".olean")
        if artifact.exists():
            artifact.rename(logdir/(tag+".previous.olean"))
        start = time.monotonic()
        rc, log = self.runner(cmd, folder, env, seconds or self.timeout)
        elapsed = time.monotonic()-start
        logfile = logdir/(tag+".log")
        logfile.write_text(log, encoding="utf8")
        ok = rc==0 and path.with_suffix(".olean").is_file() and not re.search(
            r"(?m)\bsorry(Ax)?\b|: error\b|never executed|never elaborated|^.*\b(FAILED|SKIPPED)\b",log)
        if axioms:
            ok = ok and tools.parse(log, *axioms)==axioms[1]
        row = dict(module=name, tag=tag, ok=ok, rc=rc, seconds=elapsed, log=str(logfile),
                   source=tools.digest(source), log_hash=tools.digest(log), chars=len(log))
        self.rows.append(row)
        save(logdir/(tag+".json"),row)
        return row, log

    def diagnose(self, name, source, log, row, folder, axioms=None):
        diag = tools.extract(log)
        kind = strategy.category(row,log)
        detail = tools.diagnostics(log) if not diag else f"{diag[0]}:{diag[1]} "+' '.join(diag[2:])
        key = tools.digest(str((self.spec["environment"],name,kind,detail)))
        times, same = tools.seen(self.db,key,tools.digest(source))
        row.update(route=kind, first=detail[:800], repeats=times)
        if self.spec.get("knowledge_db"):
            row["hints"]=strategy.hints(self.spec,detail)
        if kind in ("memory","storage","integrity"):
            row["next"]={"memory":"reduce parallelism","storage":"repair workspace","integrity":"review source"}[kind]
            return
        if same or times>=3:
            row["next"]="decompose or revise context"
            return
        if kind=="lookup":
            token = re.search(r"(?i)unknown (?:identifier|constant|namespace|module)\s+['‘\x60]?([\w.']+)",detail)
            if token:
                row["lookup"]=index.lookup(self.spec.get("libraries",[]),token[1].rstrip("'"),self.db)
        if not self.spec.get("suggest", True) or getattr(os,"getloadavg",lambda:(0,))()[0] > (os.cpu_count() or 1):
            return
        def probe(label, text):
            d = self.out/("repair-"+name)/label
            env = self.env
            # The failed module is compiled in a fresh tree with the same upstream artifacts.
            child = Worker(self.spec,d,self.state,self.lean,
                           dict(env,LEAN_PATH=str(folder)+os.pathsep+env["LEAN_PATH"]),self.runner)
            try:
                item, result = child.check(d,name,text,min(10,self.timeout),axioms=axioms,tag=label)
                self.rows.extend(child.rows)
                return item["ok"],result
            finally:
                child.pool.shutdown()
        if kind in ("timeout","profile"):
            _, result = probe("trace",trace(source))
            row["entered"]=re.findall(r"LP_TACTIC (\d+)", result)[-1:]
        if diag and kind in ("close","rewrite","types"):
            tactics = tools.choose(diag[3])
            patch = tools.edit(source.encode(),diag,tools.portfolio(tactics))
            if patch:
                ok, result = probe("portfolio",patch[0].decode())
                hits = re.findall(r"(?m)^LP3_PICK_(\d+)\s*$",result)
                if ok and hits and int(hits[-1])<len(tactics):
                    tactic = tactics[int(hits[-1])]
                    text = tools.edit(source.encode(),diag,tactic)[0].decode()
                    if probe("single",text)[0]:
                        row["suggestion"]=tactic
                        return
        for label, text in candidates(source,diag,log,self.spec.get("shape"),self.spec.get("line")):
            if probe(label,text)[0]:
                row["suggestion"]=label
                break

    def batch(self, sources, graph, folder, salt, targets, axioms=None):
        require(sources and set(graph)==set(sources) and set(targets)<=set(graph), "scope")
        for name,deps in graph.items():
            require(re.fullmatch(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)*",name) and
                    isinstance(deps,list) and set(deps)<=set(graph), "module or dependency")
        topo = TopologicalSorter(graph)
        topo.prepare()
        times={}
        for name in graph:
            path=self.state/(tools.digest(salt+name)+".time")
            if path.exists():
                times[name]=read(path)
        rank=strategy.priorities(graph,times)
        public=strategy.isolated(self.spec,sources)
        plan=dict(priority=rank,interface=public,order=[])
        self.plans.append(plan)
        def output_key(name):
            return strategy.dependency_key(artifacts(folder,name),keys[name],public,
                                           [(d,keys[d]) for d in graph[name]])
        import heapq
        ready=[]
        status, keys, pending = {}, {}, {}
        from concurrent.futures import wait, FIRST_COMPLETED
        def task(name, key, seconds):
            row,log=self.check(folder,name,sources[name],seconds,axioms=axioms)
            if row["ok"]:
                files = artifacts(folder,name)
                with tempfile.TemporaryDirectory(dir=self.state) as tmp:
                    for file in files:
                        shutil.copy2(file,Path(tmp)/file.name)
                    save(Path(tmp)/"meta.json",dict(files={x.name:index.digest(x) for x in files},
                                                    seconds=row["seconds"], key=key))
                    try:
                        Path(tmp).rename(self.state/key)
                    except OSError:
                        if not (self.state/key).is_dir():
                            raise
                save(self.state/(tools.digest(salt+name)+".time"),row["seconds"])
            return row,log
        failures=[]
        while topo.is_active():
            for name in topo.get_ready():
                heapq.heappush(ready,(-rank[name],name))
            while ready and len(pending)<self.jobs:
                _,name=heapq.heappop(ready)
                plan["order"].append(name)
                if not all(status[d] for d in graph[name]):
                    status[name]=False
                    self.rows.append(dict(module=name,blocked=True,ok=False))
                    topo.done(name)
                    continue
                key=tools.digest(json.dumps([salt,name,sources[name],[(d,keys[d]) for d in graph[name]]]))
                keys[name]=key
                cache=self.state/key
                if name not in targets and not self.spec.get("complete") and restore(cache,folder,name):
                    keys[name]=output_key(name)
                    status[name]=True
                    self.rows.append(dict(module=name,cached=True,ok=True,key=key))
                    topo.done(name)
                    continue
                timing=self.state/(tools.digest(salt+name)+".time")
                seconds=limit(self.timeout,read(timing) if timing.exists() else None)
                pending[self.pool.submit(task,name,key,seconds)]=name
            if pending:
                for f in wait(pending,return_when=FIRST_COMPLETED).done:
                    name=pending.pop(f)
                    row,log=f.result()
                    status[name]=row["ok"]
                    if row["ok"]:
                        keys[name]=output_key(name)
                    if not row["ok"]:
                        failures.append((name,log,row))
                    topo.done(name)
        for name,log,row in failures:
            self.diagnose(name,sources[name],log,row,folder,axioms)
        return all(status.values())


def artifacts(folder,name):
    p=folder.joinpath(*name.split("."))
    return [f for f in p.parent.glob(p.name+".*") if f.is_file() and
            (f.name.startswith(p.name+".olean") or f.suffix in (".ir",".ilean"))]


def restore(cache,folder,name):
    try:
        meta=read(cache/"meta.json")
        dest=folder.joinpath(*name.split("."))
        files=meta["files"]
        if meta["key"]!=cache.name or dest.name+".olean" not in files:
            return False
        for file,h in files.items():
            if Path(file).name!=file or not file.startswith(dest.name+".") or index.digest(cache/file)!=h:
                return False
        dest.parent.mkdir(parents=True,exist_ok=True)
        for file in files:
            shutil.copy2(cache/file,dest.parent/file)
        return True
    except (FileNotFoundError,KeyError,ValueError):
        return False


def templates(worker, jobs, answers, edits):
    """Batch a trusted model response. Edits are independent of one another."""
    parsed = tools.split_answer(answers)
    expected = [k for d in jobs for k in tools.job(d)[0]["targets"]]
    require(expected and sorted(expected)==sorted(parsed), "missing, duplicate or unknown answer")
    changes = [tools.split_answer(text) for text in edits]
    require(all(c and set(c)<=set(expected) for c in changes), "unknown edit")
    def series(i, d):
        cfg,_ = tools.job(d)
        targets = cfg["targets"]
        ax = cfg["namespace"],targets
        base = {k:parsed[k] for k in targets}
        source = tools.render(d, base)
        folder = worker.out/f"template-{i}"
        folder.mkdir(parents=True)
        kind = worker.spec.get("snapshot","full")
        require(kind in ("header","full","off"),"snapshot policy")
        flags = ["--incr-"+("header-" if kind=="header" else "")+"save=state"] if changes and kind!="off" else []
        def check(src,tag,extra):
            return worker.check(folder,"Test",src,flags=extra,axioms=ax,tag=tag)
        row,log = check(source,"baseline",flags)
        if flags and not row["ok"]:
            flags=[]
            row,log = check(source,"fallback",[])
        if not row["ok"]:
            return False, (source,log,row,folder,ax)
        last = source
        ok = True
        for j,patch in enumerate(changes):
            if not set(targets).intersection(patch):
                continue
            last = tools.render(d,{k:patch.get(k,v) for k,v in base.items()})
            row,log = check(last,f"edit{j}",["--incr-load=state"] if flags else [])
            if flags and not row["ok"]:
                row,log = check(last,f"retry{j}",[])
            ok = row["ok"]
        if changes and ok:
            row,log = check(last,"cold",[])
        return row["ok"], None if row["ok"] else (last,log,row,folder,ax)
    results=list(worker.pool.map(lambda pair:series(*pair),enumerate(jobs)))
    for i,(_,failure) in enumerate(results):
        if failure:
            worker.diagnose(f"Test{i}",*failure)
    return all(ok for ok,_ in results)
