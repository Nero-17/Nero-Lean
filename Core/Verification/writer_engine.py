"""Trusted GCE writer only. Immutable operator-approved roots and complete pins required.
One fresh check per output identity. Failures require reconciliation. No ledger writes.
"""
import json,os,re,socket,time
from pathlib import Path
import strict_check as v
from strict_check import require,canonical,hashfile

def current(s):
    root=canonical(s['project_root'])
    require(not os.path.lexists(root/'.nero15-stop'),'stopped')
    cfg=v.policy(root)
    require(s['version'] and cfg['version']==s['version'] and cfg['lean_path']==s['lean_path'],'version/path drift')
    a=[a for a in cfg['approved'] if all(a[k]==s[k] for k in ('module','targets','source','sha256'))
       and ('task' not in a or a['task']==s.get('task',''))]
    require(len(a)==1 and 'frozen_types' in a[0] and 'witnesses' in a[0],'strict approval required')
    a=a[0]
    require(isinstance(s['targets'],list) and s['targets'] and len(set(s['targets']))==len(s['targets']),'invalid targets')
    require(all(re.fullmatch(r"[A-Za-z_][\w']*(?:\.[A-Za-z_][\w']*)*",n) for n in [s['module'],*s['targets']])
            and s['module']!='Verify14Audit','invalid module or target')
    probe=v.probe_source(s['module'],s['targets'],a)
    src=canonical(s['source'])
    out=canonical(s['out'])
    require(root in out.parents and root in src.parents and src.suffix=='.lean' and hashfile(src)==s['sha256'],'source or output drift')
    require(all(canonical(p).is_dir() and ':' not in p and Path(p) not in out.parents and Path(p)!=out for p in s['lean_path']),'invalid imports')
    binary=Path(cfg['lean_bin'])
    require(binary.is_absolute() and binary.name=='lean' and canonical(cfg.get('environment_root',str(root))).is_dir(),'invalid environment')
    timeout=s.get('timeout',120)
    require(type(timeout) is int and 1<=timeout<=cfg.get('max_timeout',3600),'invalid timeout')
    v.pins(cfg,binary,True)
    return cfg,a,probe

def pathfile(p):
    p=canonical(str(p))
    require(p.is_file() and p.stat().st_uid==os.getuid() and p.stat().st_nlink==1
            and (not p.stat().st_mode & 0o022 or
                 any(d.stat().st_uid==os.getuid() and not d.stat().st_mode & 0o077 for d in p.parents)),
            'untrusted evidence')
    return p

def identity(r,s,cfg,a):
    for k in ('module','source','targets','sha256','version','lean_path','task'):
        require(r[k]==s.get(k,''),'receipt mismatch '+k)
    require(r['policy_sha256']==v.digest(json.dumps(cfg,sort_keys=True).encode()) and
            r['hostname']==socket.gethostname() and r['actual_sha256']==s['sha256'] and
            r['lean_bin']==cfg['lean_bin'] and r['lean_binary_sha256']==cfg['lean_sha256'] and
            r['environment_root']==cfg.get('environment_root',s['project_root']) and
            r['dependency_sha256']==cfg['dependency_sha256'] and r['frozen_types']==a['frozen_types'] and
            r['witnesses']==a['witnesses'],'frozen evidence drift')

def evidence(r,s,passed):
    cfg,a,probe=current(s)
    identity(r,s,cfg,a)
    out=canonical(s['out'])
    require(r['out']==str(out) and r['receipt']==str(out/'receipt.json') and
            json.loads(pathfile(out/'receipt.json').read_text())==r,'receipt not durable')
    require(out.stat().st_uid==os.getuid() and out.stat().st_mode & 0o077==0,'untrusted output')
    rel=Path(*s['module'].split('.'))
    src=pathfile(out/rel.with_suffix('.lean'))
    obj=pathfile(out/rel.with_suffix('.olean'))
    require(hashfile(src)==s['sha256'] and hashfile(obj)==r['olean_sha256'] and obj.stat().st_size,'snapshot drift')
    auditfile=pathfile(out/'Verify14Audit.lean')
    require(hashfile(auditfile)==r['probe_sha256'],'probe drift')
    steps=r['steps']
    require(len(steps)==2,'missing phase')
    origin=out
    if 'compile_origin' in r:
        require(passed and str(out)==r['compile_origin']+'.v15-retry','invalid recovery origin')
        origin=canonical(r['compile_origin'])
        original=json.loads(pathfile(origin/'receipt.json').read_text())
        require(hashfile(origin/'receipt.json')==r['compile_receipt_sha256'] and
                original['steps'][0]==steps[0] and original['olean_sha256']==r['olean_sha256'],'origin drift')
        evidence(original,dict(s,out=str(origin)),False)
    for step,name,base,args in [(steps[0],'compile',origin,['-o',str(origin/rel.with_suffix('.olean')),str(origin/rel.with_suffix('.lean'))]),
                                (steps[1],'audit',out,[str(auditfile)])]:
        log=pathfile(base/(name+'.log'))
        require(step['stage']==name and step['cmd']==[cfg['lean_bin'],'-R',str(base),*args]
                and step['log']==str(log) and step['log_sha256']==hashfile(log),'phase evidence drift')
        if passed or name=='compile':
            require(type(step['rc']) is int and step['rc']==0,'unsuccessful phase')
    require("uses 'sorry'" not in (origin/'compile.log').read_text(errors='replace'),'sorry warning')
    if passed:
        require(r['ok'] is True and r['status']=='passed' and r['declaration_verified'] is True
                and r['verification_scope']=='declaration_axioms' and not r['first_error']
                and auditfile.read_text()==probe and v.audit((out/'audit.log').read_text(),s['targets'])==r['axioms'],'strict audit incomplete')
    else:
        require(r['ok'] is False and r['status']=='failed' and classify(r) in ('audit','infra'),'not an audit recovery')
    return cfg,probe,src,obj

# A diagnostic must still pass diagnostic() against the immutable source and log.
from classification import classify, excerpt, _MATH, _CONTRACT, _INFRA, _SOURCE_ERROR

def retryable(r):
    # Recovery requires operator reconciliation. Never rerun the same source.
    return False

def diagnostic(r,s):
    cfg,a,_=current(s)
    identity(r,s,cfg,a)
    out=Path(s['out'])
    rel=Path(*s['module'].split('.'))
    src=pathfile(out/rel.with_suffix('.lean'))
    log=pathfile(out/'compile.log')
    step=r['steps'][0]
    require(r['ok'] is False and r['status']=='failed' and r['out']==str(out) and r['receipt']==str(out/'receipt.json')
            and json.loads(pathfile(out/'receipt.json').read_text())==r and step['log']==str(log)
            and hashfile(src)==s['sha256'] and hashfile(log)==step['log_sha256']
            and step['cmd']==[cfg['lean_bin'],'-R',str(out),'-o',str(out/rel.with_suffix('.olean')),str(src)]
            and r['first_error'] in log.read_text(errors='replace').splitlines()
            and re.match(r'^(?:'+re.escape(str(out))+'/)?'+re.escape(str(rel))+r'\.lean:\d+:\d+: error(?:\(lean\.[A-Za-z0-9_.]+\))?:',r['first_error']),
            'unverified diagnostic')
    raw=log.read_bytes()
    require(v.digest(raw)==step['log_sha256'],'diagnostic log drift')
    return excerpt(raw.decode(errors='replace'),r['first_error'])

def replay(old,s):
    root=Path(s['project_root'])
    with v.lock(root/'.nero14-writer.lock'):
        cfg,probe,src,obj=evidence(old,s,False)
        out=canonical(s['out']+'.v15-retry')
        newer=dict(s,out=str(out))
        current(newer)
        out.mkdir(mode=0o700)
        rel=Path(*s['module'].split('.'))
        (out/rel).parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        (out/rel.with_suffix('.lean')).write_bytes(src.read_bytes())
        copy=out/rel.with_suffix('.olean')
        copy.write_bytes(obj.read_bytes())
        require(hashfile(copy)==old['olean_sha256'],'copy drift')
        auditfile=out/'Verify14Audit.lean'
        auditfile.write_text(probe)
        log=out/'audit.log'
        cmd=[cfg['lean_bin'],'-R',str(out),str(auditfile)]
        env={k:os.environ[k] for k in ('HOME','PATH','ELAN_HOME','LANG','LD_LIBRARY_PATH') if k in os.environ}
        env['LEAN_PATH']=os.pathsep.join([str(out),*s['lean_path']])
        r=dict(old,out=str(out),receipt=str(out/'receipt.json'),compile_origin=s['out'],
               compile_receipt_sha256=hashfile(Path(old['receipt'])),started=time.time(),
               probe_sha256=hashfile(auditfile),steps=[old['steps'][0]],ok=False,status='failed',
               first_error='',verification_scope='none',declaration_verified=False)
        try:
            require(current(newer)[0]==cfg,'policy changed')
            rc=v.run(cmd,Path(old['environment_root']),env,s.get('timeout',120),log)
            text=log.read_text(errors='replace')
            r['steps'].append(dict(stage='audit',cmd=cmd,rc=rc,log=str(log),log_sha256=hashfile(log)))
            require(rc==0,'timeout' if rc==124 else text[:1500] or 'audit failed')
            r['axioms']=v.audit(text,s['targets'])
            require(current(newer)[0]==cfg and hashfile(copy)==old['olean_sha256'] and auditfile.read_text()==probe,'audit drift')
            r.update(ok=True,status='passed',declaration_verified=True,verification_scope='declaration_axioms')
        except Exception as exc:
            r['first_error']=str(exc)
        r['finished']=time.time()
        v.write(out/'receipt.json',r)
        return r

def execute(spec):
    attempts=[]
    def result(kind,err='',r=None):
        return dict(ok=kind=='pass',kind=kind,first_error=str(err)[:600],receipt=r or {},attempts=attempts)
    try:
        root=canonical(spec['project_root'])
        with v.lock(root/'.nero15-engine.lock'):
            s=spec
            current(s)
            out=Path(s['out'])
            mode='full'
            if out.exists():
                mode='readback'
                r=json.loads(pathfile(out/'receipt.json').read_text())
                require(r['out']==str(out) and all(r[k]==s.get(k,'') for k in ('module','source','targets','sha256','version','task')),'conflicting output')
            else:
                r=v.check(s)
            kind=classify(r)
            err=str(r.get('first_error',''))
            receipt_path=out/'receipt.json'
            attempts.append(dict(mode=mode,out=str(out),kind=kind,first_error=err[:600],receipt=r.get('receipt'),
                                 receipt_sha256=hashfile(pathfile(receipt_path)) if receipt_path.is_file() else None))
            if kind=='pass':
                evidence(r,s,True)
                return result(kind,'',r)
            if kind in ('infra','audit') and len(r.get('steps',[]))==2 and r['steps'][-1].get('stage')=='audit':
                evidence(r,s,False)
            if kind=='math':
                err=diagnostic(r,s)
            return result(kind,err,r)
    except Exception as exc:
        kind='stopped' if str(exc)=='stopped' else 'infra' if isinstance(exc,OSError) else 'contract'
        if attempts and attempts[-1]['kind'] in ('math','pass'):
            attempts[-1].update(kind=kind,first_error=str(exc)[:600])
        return result(kind,str(exc))
