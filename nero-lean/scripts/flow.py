"""NeroLean 6. Trusted adapters only. A probe never grants final acceptance."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import ExitStack
import json
import re
from pathlib import Path
import subprocess
import threading
import time
from cluster import require
import pilot_tools as t

RULES = ("Lean 4 proof completion. No tools, file access, markdown, commands, comments, "
         "metaprogramming, native_decide, sorry or extra assumptions. Earlier declarations "
         "are available. Output only @@name then newline then by and indented tactics "
         "for each requested name.\n")
TACTIC = "by\n  solve | rfl | assumption | simp_all | omega | ring | positivity | aesop"


def simplify(d, bodies, log):
    """Remove only standalone, explicitly rejected no-op tactics. Always recheck."""
    if len(bodies)!=1:
        return None
    key,body = next(iter(bodies.items()))
    template = t.job(d)[1]
    offset = template.split("{{"+key+"}}")[0].count("\n")
    lines = body.splitlines()
    drop = set()
    for num, tactic in re.findall(r"\.lean:(\d+):\d+: error: .(d?simp). made no progress",log):
        i = int(num)-offset-1
        if 0<i<len(lines) and re.fullmatch(r"\s+"+tactic+r"(?: only)?(?: at [\w']+)?",lines[i]):
            drop.add(i)
    if drop:
        return {key:"\n".join(x for i,x in enumerate(lines) if i not in drop)}


class Pool:
    """One persistent JSON-lines adapter per lane and tier. Bounded lifetime."""
    def __init__(self, spec):
        self.s = spec
        self.local = threading.local()
        self.children = []
        self.lock = threading.Lock()

    def close(self):
        for p in self.children:
            if p.poll() is None:
                p.terminate()
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            p.stdin.close()
            p.stdout.close()

    def __call__(self, tier, prompt):
        argv = self.s["models"][tier]
        require(self.s.get("approved_adapter") is True and isinstance(argv, list)
                and argv and all(isinstance(a, str) for a in argv)
                and Path(argv[0]).is_absolute(), "trusted local model adapter required")
        timeout = self.s.get("model_timeout_s", 180)
        limit = self.s.get("session_turns", 8)
        require(type(timeout) is int and 1<=timeout<=86400 and type(limit) is int
                and 1<=limit<=256, "invalid model pool limits")
        if not hasattr(self.local, "sessions"):
            self.local.sessions = {}
        p, turns = self.local.sessions.get(tier, (None, 0))
        if p is None or p.poll() is not None or turns >= limit:
            if p and p.poll() is None:
                p.kill()
                p.wait()
            p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            with self.lock:
                self.children.append(p)
            turns = 0
        self.local.sessions[tier] = p, turns+1
        timer = threading.Timer(timeout, p.kill)
        timer.start()
        try:
            reuse = self.s.get("reuse_context") is True and turns>0
            p.stdin.write((json.dumps(dict(tier=tier, prompt=prompt, reset=not reuse))+"\n").encode())
            p.stdin.flush()
            line = p.stdout.readline(8000000)
            require(line.endswith(b"\n"), "adapter timeout or incomplete response")
            data = json.loads(line)
            return data["answer"], data.get("usage")
        finally:
            timer.cancel()


def run(spec, jobs, out, ask, verify):
    """Each job is a complete template. Only reviewed public context enters a request."""
    size = spec.get("batch_size", 4)
    lanes = spec.get("model_jobs", 1)
    checks = spec.get("jobs", 4)
    retries = spec.get("repairs", 1)
    for val, low, high in ((size,1,64),(lanes,1,64),(checks,1,256),(retries,0,5)):
        require(type(val) is int and low <= val <= high, "invalid flow limits")
    cfg = {d:t.job(d)[0] for d in jobs}
    targets = [k for d in jobs for k in cfg[d]["targets"]]
    require(targets and len(set(targets)) == len(targets), "duplicate or missing targets")
    context = {d:t.read(d/"short.txt") for d in jobs}
    groups = {}
    def group_key(d):
        return context[d], bool(cfg[d].get("hard") and "strong" in spec["models"])
    pending, solved, events = {}, {}, []
    simplified = set()
    local_left = {}
    misses = {}
    start = time.monotonic()
    def record(**row):
        events.append(dict(end=time.monotonic()-start, **row))
        with (out/"flow.jsonl").open("a", encoding="utf8") as f:
            f.write(json.dumps(events[-1])+"\n")
    def request(batch, level, patch=""):
        tier = "strong" if (level or cfg[batch[0]].get("hard")) and "strong" in spec["models"] else "fast"
        prompt = RULES + spec.get("proof_rules","") + "\n" + context[batch[0]]
        for d in batch:
            c = cfg[d]
            prompt += "\n" + c["hint"] + "\n" + c["goal"]
        prompt += patch
        pending[models.submit(ask,tier,prompt)] = ("model",batch,level,tier,prompt,time.monotonic())
    def probe(d, bodies, level):
        try:
            source = t.render(d,bodies)
        except ValueError as err:
            fail(d,bodies,level,str(err))
            return
        pending[lean.submit(verify,d,source,level)] = ("check",[d],level,bodies,None,time.monotonic())
    def fail(d,bodies,level,error):
        record(kind="failure", job=str(d), level=level, error=error)
        if level < 0:
            misses.setdefault(group_key(d),[]).append(d)
            return
        if d not in simplified and bodies:
            fixed = simplify(d,bodies,error)
            if fixed:
                simplified.add(d)
                record(kind="simplify",job=str(d))
                probe(d,fixed,level+0.5)
                return
        level = int(level)
        if level >= retries:
            return
        patch = "\nPrevious target only:\n"+json.dumps(bodies,ensure_ascii=False)+"\n"+t.diagnostics(error)
        request([d],level+1,patch)
    with ThreadPoolExecutor(lanes) as models, ThreadPoolExecutor(checks) as lean:
        for d,c in cfg.items():
            require(c.get("goal") and all("{{"+k+"}}" in c["goal"] for k in c["targets"]),
                    "reviewed goal required")
            if c.get("try_local", not c.get("hard")):
                key = group_key(d)
                local_left[key] = local_left.get(key,0)+1
                probe(d,{k:c.get("candidate",TACTIC) for k in c["targets"]},-1)
            else:
                groups.setdefault(group_key(d),[]).append(d)
        for group in groups.values():
            for i in range(0,len(group),size):
                request(group[i:i+size],0)
        def flush(key):
            group = misses.get(key,[])
            if group and (len(group)>=size or local_left[key]==0):
                request(group[:size],0)
                del group[:size]
        for key in misses:
            local_left[key] -= len(misses[key])
            while len(misses[key])>=size:
                flush(key)
            flush(key)
        while pending:
            for f in wait(pending,return_when=FIRST_COMPLETED).done:
                kind,batch,level,arg,prompt,at = pending.pop(f)
                try:
                    result = f.result()
                except Exception as exc:
                    record(kind=kind, error=type(exc).__name__, usage=None, jobs=list(map(str,batch)))
                    raise
                if kind=="check":
                    d = batch[0]
                    ok, log = result
                    record(kind=kind, job=str(d), level=level, ok=ok, seconds=time.monotonic()-at)
                    if ok:
                        solved.update(arg)
                    else:
                        fail(d,arg,level,log)
                    if level < 0:
                        key = group_key(d)
                        local_left[key] -= 1
                        flush(key)
                    continue
                answer, usage = result
                record(kind=kind, tier=arg, jobs=list(map(str,batch)), level=level,
                       usage=usage, chars=len(prompt), seconds=time.monotonic()-at)
                try:
                    parsed = t.split_answer(answer)
                except ValueError:
                    parsed = {}
                for d in batch:
                    keys = cfg[d]["targets"]
                    if all(k in parsed for k in keys):
                        probe(d,{k:parsed[k] for k in keys},level)
                    else:
                        fail(d,{},level,"Missing @@name or invalid format")
    usage = [e["usage"] for e in events if e["kind"]=="model"]
    total = sum(u["input_tokens"]+u["output_tokens"] for u in usage) if all(
        isinstance(u,dict) and all(type(u.get(k)) is int and u[k]>=0 for k in
        ("input_tokens","output_tokens")) for u in usage) else None
    t.write(out/"answer.txt","".join("@@"+k+"\n"+solved[k]+"\n" for k in targets if k in solved))
    return dict(ok=set(solved)==set(targets), calls=len(usage), tokens=total,
                unsolved=[k for k in targets if k not in solved], wall_s=time.monotonic()-start)


def execute(w,jobs):
    require(w.spec.get("approved_adapter") is True, "adapter approval required")
    require(isinstance(w.spec["models"],dict) and "fast" in w.spec["models"],
            "missing fast adapter")
    w.spec["measured_model_tokens"] = None
    def verify(d,source,level):
        c = t.job(d)[0]
        folder = w.out/f"flow-{jobs.index(d)}-{level+1}"
        row,log = w.check(folder,"Test",source,axioms=(c["namespace"],c["targets"]))
        return row["ok"],log
    with ExitStack() as stack:
        pool = Pool(w.spec)
        stack.callback(pool.close)
        result = run(w.spec,jobs,w.out,pool,verify)
        w.plans.append(result)
        w.spec["measured_model_tokens"] = result["tokens"]
        return result["ok"]
