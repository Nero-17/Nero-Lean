"""Bounded Beam sessions for speculative proof edits in trusted workspaces."""
from pathlib import Path
import json
import re
import shutil
import subprocess
import time
import uuid

from cluster import require
import pilot_tools as tools


def variants(source, trials):
    groups = []
    for m in re.finditer(r"(?m)^(?:theorem|lemma) +(\w+) [^\n]*? := ([^\n]+)$", source):
        name, body = m.groups()
        if m.end() < len(source)-1 and source[m.end()+1].isspace() and source[m.end()+1] != "\n":
            continue
        simple = re.fullmatch(r"by exact ([\w.' ]+)", body)
        options = list(trials.get(name, []))
        if simple:
            options.append(simple[1])
        if not options:
            continue
        require(len(options)<=64 and all(isinstance(x,str) and 0<len(x)<=2000 and
                not re.search(r"[\r\n#;]|--|/-|\b(?:sorry|admit|axiom|native_decide|run_cmd|unsafe|theorem|def|macro|elab)\b",x)
                for x in options), "untrusted proof option")
        groups.append((name,m.span(2),list(dict.fromkeys([body,*options]))))
    names=[x[0] for x in groups]
    require(set(trials)<=set(names) and len(set(names))==len(names), "ambiguous or missing proof slot")
    return groups


def ready(data, path, version):
    r=data["result"]
    return (data["ok"] is True and Path(r["path"]).resolve()==path.resolve()
            and type(r["version"]) is int and r["version"]>version
            and r["readiness"]["save_ready"] is True and r["document_progress"]["done"] is True
            and r["diagnostics"]["counts"]["error"]==0 and r["diagnostics"]["counts"]["warning"]==0)


def session(w, source, groups, slot, binary):
    folder=w.out/f"resident{slot}"
    folder.mkdir()
    path=Path.cwd()/("NeroWarm"+uuid.uuid4().hex+".lean")
    cli=[binary,"--root",str(Path.cwd()),"--session-dir",str(folder/"session")]
    def call(*args, timeout=5):
        return subprocess.run([*cli,*args],env=w.env,timeout=timeout,capture_output=True,text=True)
    start=time.monotonic()
    choices=[]
    with (folder/"server.log").open("w") as log:
        proc=subprocess.Popen([*cli,"serve"],env=w.env,stdout=log,stderr=log,stdin=subprocess.DEVNULL)
        try:
            version=0
            for name,(a,b),bodies in groups:
                passed=[]
                for i,body in enumerate(bodies):
                    text=source[:a]+body+source[b:]
                    path.write_text(text,encoding="utf8")
                    base=folder/f"{name}-{i}"
                    base.with_suffix(".txt").write_text(text,encoding="utf8")
                    while True:
                        require(proc.poll() is None,"Beam session exited")
                        r=call("sync",path.name,"+all-diagnostics",timeout=w.timeout)
                        if "noLiveSession" not in r.stdout:
                            break
                        require(time.monotonic()-start<min(10,w.timeout),"Beam unavailable")
                        time.sleep(.05)
                    dest=base.with_suffix(".log")
                    dest.write_text(r.stdout+"\n"+r.stderr,encoding="utf8")
                    data=json.loads(r.stdout)
                    require(data.get("ok") is True,"Beam protocol error")
                    ok=ready(data,path,version) and r.returncode==0 and path.read_text(encoding="utf8")==text
                    version=data["result"]["version"]
                    w.rows.append(dict(module=name,tag="warm",slot=slot,version=version,ok=ok,
                        seconds=time.monotonic()-start,source=tools.digest(text),log=str(dest),length=len(body)))
                    if ok:
                        passed.append(body)
                    start=time.monotonic()
                if passed:
                    choices.append((a,b,min(passed,key=len)))
        finally:
            path.unlink(missing_ok=True)
            try:
                if proc.poll() is None:
                    call("stop")
                proc.wait(timeout=4)
            except (OSError,subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
    return choices


def optimize(w,source):
    trials=w.spec.get("proof_trials",{})
    if w.spec.get("resident",True) is False:
        return source
    try:
        groups=variants(source,trials)
    except ValueError:
        if trials:
            raise
        w.plans.append(dict(fallback="ambiguous automatic proof slots"))
        return source
    if not groups:
        return source
    if not trials and len(groups)==1:
        _,(a,b),options=groups[0]
        w.plans.append(dict(direct="single exact term, no Beam startup"))
        return source[:a]+options[-1]+source[b:]
    count=min(w.jobs,len(groups),w.spec.get("sessions",2))
    require(type(count) is int and count>=1,"invalid session count")
    binary=shutil.which("lean-beam",path=w.env.get("PATH"))
    if not binary:
        w.plans.append(dict(fallback="Beam not installed"))
        return source
    tasks=[w.pool.submit(session,w,source,groups[i::count],i,binary) for i in range(count)]
    edits=[]
    for f in tasks:
        try:
            edits.extend(f.result())
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as e:
            w.plans.append(dict(fallback=str(e)))
    for a,b,body in sorted(edits,reverse=True):
        source=source[:a]+body+source[b:]
    return source
