"""Trusted GCE writer only. No sandbox for untrusted Lean, plugins, imports or policies.
Policy, toolchain and dependency paths must be operator-reviewed, immutable during runs.
Use a private project_root and atomically publish one approved job per inbox/*.json.
Stop by creating .nero14-stop. Explicit restart after authorized removal only.
"""
import fcntl, hashlib, json, os, re, signal, socket, subprocess, time, uuid
from pathlib import Path
from contextlib import contextmanager

def require(cond,msg):
    if not cond:
        raise ValueError(msg)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def canonical(s):
    p=Path(s)
    require(p.is_absolute() and p.resolve()==p and str(p)==s,'absolute canonical path required')
    return p

def write(p,data):
    tmp=p.with_name('.'+uuid.uuid4().hex)
    with tmp.open('x') as f:
        os.fchmod(f.fileno(),0o600)
        json.dump(data,f,ensure_ascii=False,indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,p)

@contextmanager
def lock(p):
    with os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600),'w') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def policy(root):
    require(not os.path.lexists(root/'.nero14-stop'),'stopped')
    p=canonical(str(root/'.nero14-policy.json'))
    require(p.stat().st_uid==os.getuid() and not p.stat().st_mode & 0o022,'unsafe policy owner or mode')
    cfg=json.loads(p.read_text())
    require(cfg.get('enabled') is True and cfg['hostname']==socket.gethostname()
            and Path("/sys/class/dmi/id/product_name").read_text().strip()=="Google Compute Engine",'disabled or wrong GCE host')
    return cfg

def run(cmd,cwd,env,seconds,log):
    with log.open('xb') as f:
        child=subprocess.Popen(cmd,cwd=cwd,env=env,stdin=subprocess.DEVNULL,
            stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            return child.wait(timeout=seconds)
        except BaseException as exc:
            try:
                os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            if isinstance(exc,subprocess.TimeoutExpired):
                return 124
            raise

def audit(text,targets):
    found={}
    for line in text.strip().splitlines():
        m=re.fullmatch(r"'([^']+)' (?:does not depend on any axioms|depends on axioms: \[([^\]]*)\])",line.strip())
        require(m and m[1] in targets and m[1] not in found,'unexpected audit output: '+line[:300])
        names=[s.strip() for s in (m[2] or '').split(',') if s.strip()]
        require(set(names)<={'propext','Classical.choice','Quot.sound'},'unauthorized axioms: '+str(names))
        found[m[1]]=names
    require(set(found)==set(targets),'missing axiom report')
    return found

def hashfile(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()

def pins(cfg,binary,strict):
    dependencies=cfg.get('dependency_sha256',{})
    require(isinstance(dependencies,dict),'dependency mapping required')
    if strict:
        require('dependency_sha256' in cfg and 'lean_sha256' in cfg,'missing dependency or toolchain lock')
        require(not cfg['lean_path'] or dependencies,'missing import lock')
    actual=hashfile(binary)
    require(cfg.get('lean_sha256',actual)==actual,'toolchain drift')
    for path,expected in dependencies.items():
        require(hashfile(canonical(path))==expected,'dependency drift: '+path)
    return actual

def probe_source(module,targets,a):
    base='import '+module+'\n'
    if 'frozen_types' in a or 'witnesses' in a:
        types=a.get('frozen_types')
        witnesses=a.get('witnesses')
        require(isinstance(types,dict) and set(types)==set(targets) and isinstance(witnesses,dict),'incomplete frozen contract')
        base+='import Lean\nset_option autoImplicit false\nset_option linter.unusedVariables false\n'
        for i,(n,value) in enumerate([*types.items(),*witnesses.items()]):
            require(re.fullmatch(r"[A-Za-z_][\w']*(?:\.[A-Za-z_][\w']*)*",n) and isinstance(value,str) and value.strip(),'bad frozen declaration')
            witness=i>=len(types)
            expected='Verify14Frozen'+str(i)
            if witness:
                base+='def '+expected+' := ('+value+')\n'
            else:
                base+='theorem '+expected+' : ('+value+') := @'+n+'\n'
            base+='run_cmd do\n  let env ← Lean.getEnv\n'
            if not witness:
                base+='  unless (env.getModuleIdx? `'+module+').isSome && env.getModuleIdxFor? `'+n+' == env.getModuleIdx? `'+module+' do\n    throwError "wrong declaration origin"\n'
            base+='  let some (.'+('defnInfo' if witness else 'thmInfo')+' actual) := env.find? `'+n+' | throwError "wrong declaration kind"\n'
            base+='  let some (.'+('defnInfo' if witness else 'thmInfo')+' expected) := env.find? `'+expected+' | throwError "missing contract"\n'
            if witness:
                base+='  unless actual.type == expected.type do\n    throwError "witness type mismatch"\n'
            base+='  unless actual.'+('value' if witness else 'type')+' == expected.'+('value' if witness else 'type')+' do\n    throwError "frozen declaration mismatch"\n'
    return base+'set_option format.width 100000\n'+''.join('#print axioms '+n+'\n' for n in targets)

def check(spec):
    r={k:spec.get(k,'') for k in ('task','module','source','targets','sha256','version','out')}
    r.update(declaration_verified=False,verification_scope='none',ok=False,status='rejected',first_error='',started=time.time(),hostname=socket.gethostname(),steps=[])
    receipt=None
    try:
        root=canonical(spec['project_root'])
        require(root.is_dir(),'missing root')
        with lock(root/'.nero14-writer.lock'):
            cfg=policy(root)
            module=spec['module']
            targets=spec['targets']
            require(isinstance(targets,list) and targets and len(set(targets))==len(targets),'invalid targets')
            require(all(re.fullmatch(r"[A-Za-z_][\w']*(?:\.[A-Za-z_][\w']*)*",n) for n in [module,*targets]),'invalid identifier')
            require(module!='Verify14Audit','reserved module')
            require(spec['version'] and spec['version']==cfg['version'] and spec['lean_path']==cfg['lean_path'],'version or path drift')
            matches=[a for a in cfg['approved'] if all(spec[k]==a[k] for k in ('module','source','sha256','targets')) and
                        ('task' not in a or a['task']==r['task']) ]
            require(len(matches)==1,'unapproved or ambiguous source or targets')
            approval=matches[0]
            probe_text=probe_source(module,targets,approval)
            strict='frozen_types' in approval
            src=canonical(spec['source'])
            out=canonical(spec['out'])
            require(root in src.parents and src.suffix=='.lean' and src.is_file(),'invalid source')
            require(root in out.parents and out.parent.is_dir() and not out.exists(),'fresh private output required')
            paths=[canonical(p) for p in cfg['lean_path']]
            require(all(p.is_dir() and ':' not in str(p) and p not in out.parents and p!=out for p in paths),'invalid import path')
            cwd=canonical(cfg.get('environment_root',str(root)))
            binary=Path(cfg['lean_bin'])
            require(binary.is_absolute() and binary.name=='lean' and binary.is_file() and cwd.is_dir(),'invalid toolchain')
            budget=spec.get('timeout',120)
            require(type(budget) is int and 1<=budget<=cfg.get('max_timeout',3600),'invalid timeout')
            tool_hash=pins(cfg,binary,strict)
            data=src.read_bytes()
            r['actual_sha256']=digest(data)
            require(r['actual_sha256']==spec['sha256'],'source drift')
            out.mkdir(mode=0o700)
            receipt=out/'receipt.json'
            r.update(status='failed',receipt=str(receipt),lean_path=spec['lean_path'],environment_root=str(cwd),
                     policy_sha256=digest(json.dumps(cfg,sort_keys=True).encode()),lean_bin=str(binary),
                     lean_binary_sha256=tool_hash,dependency_sha256=cfg.get('dependency_sha256',{}),
                     probe_sha256=digest(probe_text.encode()),frozen_types=approval.get('frozen_types'),witnesses=approval.get('witnesses'))
            try:
                rel=Path(*module.split('.'))
                snapshot=out/rel.with_suffix('.lean')
                obj=out/rel.with_suffix('.olean')
                snapshot.parent.mkdir(parents=True,exist_ok=True)
                snapshot.write_bytes(data)
                probe=out/'Verify14Audit.lean'
                probe.write_text(probe_text)
                env={k:os.environ[k] for k in ('HOME','PATH','ELAN_HOME','LANG','LD_LIBRARY_PATH') if k in os.environ}
                env['LEAN_PATH']=os.pathsep.join(map(str,[out,*paths]))
                deadline=time.monotonic()+budget
                for name,args in [('compile',['-o',str(obj),str(snapshot)]),('audit',[str(probe)])]:
                    require(policy(root)==cfg,'policy changed')
                    log=out/(name+'.log')
                    cmd=[str(binary),'-R',str(out),*args]
                    left=deadline-time.monotonic()
                    require(left>0,'timeout')
                    rc=run(cmd,cwd,env,left,log)
                    raw=log.read_bytes()
                    text=raw.decode(errors='replace')
                    r['steps'].append(dict(stage=name,cmd=cmd,rc=rc,log=str(log),log_sha256=digest(raw)))
                    if rc:
                        raise ValueError('timeout' if rc==124 else next((s for s in text.splitlines() if 'error' in s.lower()),text[:1500] or 'exit '+str(rc)))
                    if name=='compile':
                        require(obj.is_file() and not obj.is_symlink() and obj.stat().st_size,'no fresh olean')
                        require("uses 'sorry'" not in text,'sorry warning')
                        r['olean_sha256']=digest(obj.read_bytes())
                    else:
                        r['axioms']=audit(text,targets)
                require(src.read_bytes()==data==snapshot.read_bytes() and digest(obj.read_bytes())==r['olean_sha256'] and policy(root)==cfg,'inputs or outputs changed')
                require(probe.read_text()==probe_text and pins(cfg,binary,strict)==tool_hash,'audit or toolchain changed')
                r.update(ok=True,status='passed',declaration_verified=strict,
                         verification_scope='declaration_axioms' if strict else 'compile_axioms')
            except Exception as exc:
                r['first_error']=str(exc)
            r['finished']=time.time()
            write(receipt,r)
    except BlockingIOError:
        r.update(status='busy',first_error='writer busy',ok=False)
    except Exception as exc:
        r.update(ok=False,declaration_verified=False,status='failed' if receipt else 'rejected',first_error=str(exc))
    return r

def serve(project_root,once=False,interval=1):
    root=canonical(project_root)
    with lock(root/'.nero14-service.lock'):
        policy(root)
        write(root/'.nero14-service.json',dict(pid=os.getpid(),started=time.time(),host=socket.gethostname()))
        inbox=root/'inbox'
        done=root/'receipts'
        for d in (inbox,done):
            canonical(str(d)).mkdir(mode=0o700,exist_ok=True)
        while not os.path.lexists(root/'.nero14-stop'):
            for p in sorted(inbox.glob('*.json')):
                if os.path.lexists(root/'.nero14-stop'):
                    return
                dest=done/p.name
                if dest.exists():
                    continue
                try:
                    spec=json.loads(canonical(str(p)).read_text())
                    require(spec['project_root']==str(root),'foreign root')
                    result=check(spec)
                except Exception as exc:
                    result=dict(status='rejected',ok=False,first_error=str(exc))
                if result['status']=='busy' or result['first_error']=='stopped':
                    break
                write(dest,result)
            if once:
                return
            time.sleep(max(0.2,interval))

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('project_root')
    parser.add_argument('--once',action='store_true')
    args=parser.parse_args()
    def stop(signum,frame):
        (canonical(args.project_root)/'.nero14-stop').touch(mode=0o600,exist_ok=True)
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGINT,stop)
    serve(args.project_root,args.once)
