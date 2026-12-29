import argparse, concurrent.futures as cf, hashlib,json,os,socket,subprocess,sys,signal,tempfile,types
from pathlib import Path
import pool, strict_check, classification
HOST=socket.gethostname()
def need(b,msg):
    if not b: raise ValueError(msg)
def sha(b): return hashlib.sha256(b).hexdigest()
def load(path):
    need(path.resolve()==path and path.is_file() and path.stat().st_uid==os.getuid() and not path.stat().st_mode&0o022,'unsafe file '+str(path))
    return path.read_bytes()
def contract(a):
    t=a['targets']
    need(isinstance(t,list) and t and len(set(t))==len(t) and set(t)==set(a['frozen_types']) and isinstance(a['witnesses'],dict),'missing frozen contract')
    return {k:a[k] for k in ('module','targets','frozen_types','witnesses')}
def build(root,actor,base,manifest,pin,v):
    raw=load(manifest)
    need(sha(raw)==pin,'manifest digest mismatch')
    m=json.loads(raw)
    old=load(base)
    need(sha(old)==m['policy_sha256'],'base policy drift')
    cfg=json.loads(old)
    need(cfg['version']==m['version'] and cfg['enabled'] is True and cfg['hostname']==HOST and m['actor_id']==actor,'authority mismatch')
    cfg.update(actor_id=actor,approved=[],manifest_sha256=pin)
    seen=set()
    for a in m.get('tasks',m.get('approved',[])):
        key=a.get('id',a.get('task'))
        need(isinstance(key,str) and key and key not in seen,'bad approval')
        seen.add(key)
        cfg['approved'].append(dict(task=key,**contract(a)))
    need(seen,'empty manifest')
    v.write(root/'lanes-policy.json',cfg)
    return dict(count=len(seen),sha256=sha(load(root/'lanes-policy.json')))
def queue(root,action,payload):
    return pool.run(root,action,payload)
def strict(r,spec,a):
    return (r.get('ok') is True and r.get('status')=='passed' and r.get('declaration_verified') is True
            and r.get('verification_scope')=='declaration_axioms' and r.get('actual_sha256')==spec['sha256']
            and all(r.get(k)==spec[k] for k in ('task','module','targets','version','source','sha256','out'))
            and r.get('frozen_types')==a['frozen_types'] and r.get('witnesses')==a['witnesses']
            and [(i['stage'],i['rc']) for i in r['steps']]==[('compile',0),('audit',0)]
            and set(r['axioms'])==set(a['targets']) and all(set(x)<={'propext','Classical.choice','Quot.sound'} for x in r['axioms'].values()))
def verify(root,actor,raw,v,j):
    slot=j['slot']
    need(type(slot)==int and 1<=slot<=2000,'bad slot')
    d=Path(tempfile.mkdtemp(prefix='slot%d-'%slot,dir=root))
    v.write(d/'take.json',j)
    r={}
    try:
        task=j['task']
        cfg=json.loads(raw)
        a,=[a for a in cfg['approved'] if a['task']==task['id']]
        need(contract(a)==contract(task),'task contract drift')
        need(task.get('version',cfg['version'])==cfg['version'],'task version drift')
        src=Path(j['source'])
        data=load(src)
        need(sha(data)==j['sha256'],'source drift')
        copy=d/'candidate.lean'
        copy.write_bytes(data)
        a=dict(a,source=str(copy),sha256=sha(data))
        cfg.update(approved=[a])
        v.write(d/'.nero14-policy.json',cfg)
        spec=dict(task=a['task'],module=a['module'],targets=a['targets'],source=str(copy),sha256=j['sha256'],
                  project_root=str(d),out=str(d/'out'),lean_path=cfg['lean_path'],version=cfg['version'],timeout=min(120,cfg.get('max_timeout',120)))
        v.write(d/'spec.json',spec)
        need(load(root/'lanes-policy.json')==raw and not stopped(root),'closed or changed')
        live=queue(root,'status',{})
        need(not live['stopped'] and live['version']==cfg['version'] and live['project']==cfg['project'] and live['plan_sha256']==cfg['plan_sha256'],'queue closed or changed')
        r=v.check(spec)
        need(strict(r,spec,a),r.get('first_error') or 'strict audit failed')
        need(json.loads(load(d/'out/receipt.json'))==r and load(src)==data and load(root/'lanes-policy.json')==raw,'evidence drift')
        passed=True
    except Exception as exc:
        r.update(ok=False,status='failed',first_error=str(exc))
        passed=False
    rec=d/'result.json'
    f=dict(actor_id=actor,lease=j['lease'],sha256=j['sha256'],passed=passed,kind='strict' if passed else ('math' if classification.classify(r)=='math' else 'review'),receipt=str(rec))
    r.update(raw_receipt=r.get('receipt'),slot=slot,queued_source=j['source'],policy_input_sha256=sha(raw),**f)
    v.write(rec,r)
    v.write(d/'finish.json',f)
    ans=queue(root,'finish',dict(f,plan_sha256=json.loads(raw)['plan_sha256']))
    v.write(d/'ack.json',ans)
    return dict(f,state=ans['state'])
def stopped(root):
    return any(os.path.lexists(root/n) for n in ('.lanes-stop','.nero14-stop'))
def drain(root,actor,raw,v,jobs,limit):
    results=[]
    pending=set()
    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        while True:
            while len(pending)<jobs and len(results)+len(pending)<limit and not stopped(root):
                need(load(root/'lanes-policy.json')==raw,'policy changed')
                j=queue(root,'take',dict(actor_id=actor,plan_sha256=json.loads(raw)['plan_sha256']))
                if j['task'] is None: break
                pending.add(ex.submit(verify,root,actor,raw,v,j))
            if not pending: break
            done,pending=cf.wait(pending,return_when=cf.FIRST_COMPLETED)
            results.extend(f.result() for f in done)
    return results
def run(root,actor,approval,jobs,limit,plan):
    with strict_check.lock(root/'.lanes-writer.lock'):
        raw=load(root/'lanes-policy.json')
        cfg=json.loads(raw)
        state=queue(root,'status',{})
        need(cfg['hostname']==HOST and cfg['enabled'] is True and cfg['actor_id']==actor and sha(raw)==approval,'policy mismatch')
        need(not state['stopped'] and not stopped(root) and state['plan_sha256']==plan==cfg['plan_sha256'],'closed or stale')
        need(state['version']==cfg['version'] and state['project']==cfg['project'],'wrong scope')
        need(1<=jobs<=state['slots'] and limit>0,'invalid capacity')
        return drain(root,actor,raw,strict_check,jobs,limit)
