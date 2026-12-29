"""Private, manually started experiment spool. Never signs native receipts."""
import os,sys,json,time,hashlib,fcntl,socket,signal,re,secrets,contextlib
from pathlib import Path
from collections import Counter
import review_api,dependency_graph
from review_api import need,read,digest

def save(path,obj):
    tmp=path.with_name('.tmp15-'+secrets.token_hex(10))
    with tmp.open('x') as f:
        json.dump(obj,f,ensure_ascii=False,allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path)
    d=os.open(path.parent,os.O_DIRECTORY)
    try: os.fsync(d)
    finally: os.close(d)

@contextlib.contextmanager
def lock(path,blocking=True):
    with os.fdopen(os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),'r+') as f:
        fcntl.flock(f,fcntl.LOCK_EX|(0 if blocking else fcntl.LOCK_NB))
        yield

def roots(c):
    w,o=Path(c['work']),Path(c['out'])
    need(w.is_absolute() and o.is_absolute() and o.resolve()==o and o.is_dir() and
         not w.resolve().is_relative_to(o) and not o.is_relative_to(w.resolve()),'isolated absolute roots')
    return w,o

def stopped(c):
    w,o=roots(c)
    return any(os.path.lexists(p) for p in [o/'.nero15-stop',o/'.nero14-stop',w/'.nero14-stop',
        w/'.nero15-stop',*c.get('stop_files',[])]) or ((o/'experiment14.json').exists() and
        read(o/'experiment14.json').get('paused') is not False)

def manifest(c):
    w,o=roots(c)
    f=Path(c['manifest_file'])
    need(f.is_absolute() and f.resolve().is_relative_to(o),'manifest root')
    raw=f.read_bytes()
    need(hashlib.sha256(raw).hexdigest()==c['manifest_sha256'],'manifest hash')
    m=json.loads(raw)
    need(m['hostname']==socket.gethostname() and m['arm'] and
         all(c[k]==m[k] for k in ('project','version')),'wrong project, version or host')
    tasks={t['id']:t for t in m['tasks']}
    need(len(tasks)==len(m['tasks']) and set(tasks)==set(c['reserved_tasks']) and tasks,'reserved task drift')
    need(len(set(t['module'] for t in tasks.values()))==len(tasks),'duplicate module')
    leases=set()
    for k,t in tasks.items():
        need(re.fullmatch('[A-Za-z0-9_-][A-Za-z0-9_.-]{0,199}',k) and
             t['actor_id']==c['worker_ids'][t['actor']] and t['lease'] and t['lease'] not in leases and
             t['target'] and t['targets'] and t['module'] and isinstance(t['prefix'],str) and
             isinstance(t['suffix'],str) and isinstance(t['deps'],list) and set(t['deps'])<=tasks.keys(),'invalid task')
        if t.get('experimental') is True and t.get('route')=='recheck':
            source=Path(t['existing_source'])
            need(source.is_absolute() and source.resolve().is_relative_to(o) and digest(source)==t['old_sha256'],'recheck source')
        leases.add(t['lease'])
    done=set()
    while len(done)<len(tasks):
        more={k for k,t in tasks.items() if set(t['deps'])<=done}-done
        need(more,'dependency cycle')
        done.update(more)
    return tasks

def identity(c,p,role):
    return p.get('actor')==c[role] and p.get('actor_id')==c[role+'_id'] and bool(p.get('actor_id'))

def admitted(c,g):
    return (not stopped(c) and review_api.gate(c,g) and all(c[x]==g[x] for x in ('project','version'))
        and read(c['handoff_file']).get('manifest_sha256')==c['manifest_sha256'])

def state(c):
    f=Path(c['out'])/'queue15.json'
    need(not f.is_symlink(),'state link')
    s=read(f) if f.exists() else dict(manifest=c['manifest_sha256'],handoff=c['handoff_sha256'],jobs={},events=[])
    need(s['manifest']==c['manifest_sha256'] and s['handoff']==c['handoff_sha256'],'queue identity drift')
    return s

def record(c,s,k,action):
    s['events'].append(dict(task=k,action=action,ts=time.time()))
    save(Path(c['out'])/'queue15.json',s)

def node(t,g):
    if t.get('experimental') is True:
        need(t['id'] not in g['nodes'] and all(x['module']!=t['module'] for x in g['nodes'].values()),'legacy task or module conflict')
        return dict(stage='review' if t.get('route')=='recheck' else 'queued',module=t['module'],
            flags=[],pending=t['deps'],path=t.get('existing_source'),sha256=t.get('old_sha256'))
    return g['nodes'].get(t['id'])

def eligible(t,g,s):
    n=node(t,g)
    if not n or n['stage'] not in ('queued','review','verify') or n['module']!=t['module'] or n['flags']:
        return False
    if n['stage']!='queued' and t.get('old_sha256')!=n.get('sha256'): return False
    if not set(n['pending'])<=set(t['deps']) or time.time()>=t['expires']: return False
    for x in t['deps']:
        j=s['jobs'].get(x,{})
        if j.get('stage')!='pass' or digest(j['source'])!=j['sha256'] or digest(j['receipt'])!=j['receipt_sha256']:
            return False
    return True

def next_tasks(tasks,g,s):
    return [k for k,t in tasks.items() if (k not in s['jobs'] or can_retry(t,s['jobs'][k])) and eligible(t,g,s)]

def can_retry(t,j):
    cap=t.get('max_retries',2)
    return (type(cap) is int and j['stage']=='math' and j['mode']=='production'
            and len(j.get('history',[]))<min(cap,3))

def short(j):
    r={x:j[x] for x in ('stage','sha256','mode') if x in j}
    if j['stage']=='math':
        import task_packet
        msg=j['result'].get('first_error','')
        r['first_error']=task_packet.make(dict(id='repair',target='target',route='direct',first_error=msg))['packet'].get('first_error','')
    return r

def enqueue(c,p,t,g,s,batch=False):
    import task_packet
    o=Path(c['out'])
    k=t['id']
    packet=task_packet.make(t)
    need(packet['ready'],'packet blocked')
    n=node(t,g)
    if packet['route']=='recheck':
        need(n['stage'] in ('review','verify') and not p.get('body') and
             t.get('old_sha256')==n['sha256'],'frozen recheck required')
        b=Path(n['path']).read_bytes()
    else:
        need(packet['model_required'] and n['stage']=='queued','requires separate strict/final workflow')
        need(isinstance(p['body'],str) and p['body'].strip(),'empty proof')
        source=task_packet.wrap(t,p['body'])
        need(source==t['prefix']+p['body']+t['suffix'],'template drift')
        b=source.encode()
    h=hashlib.sha256(b).hexdigest()
    history=[]
    if k in s['jobs']:
        old=s['jobs'][k]
        if h==old['sha256']:
            return dict(duplicate=True,stage=old['stage'],sha256=h,source=old['source'])
        need(can_retry(t,old) and p.get('retry_of')==old['sha256'],'conflicting submission')
        history=old.get('history',[])+[{key:v for key,v in old.items() if key!='history'}]
        need(all(x['sha256']!=h for x in history),'previously failed digest')
    need(eligible(t,g,s) and task_packet.make(t)['ready'],'not eligible')
    n=node(t,g)
    if n['stage']!='queued': need(h==n['sha256'],'recheck drift')
    d=o/'sources'/k
    need(d.resolve()==d,'source link')
    d.mkdir(mode=0o700,parents=True,exist_ok=True)
    f=d/(h+'.lean')
    need(not f.is_symlink(),'source link')
    if not f.exists():
        with f.open('xb') as out:
            out.write(b)
            out.flush()
            os.fsync(out.fileno())
    need(digest(f)==h,'source drift')
    j=dict(stage='queued',history=history,source=str(f),sha256=h,actor=t['actor'],actor_id=t['actor_id'],
           submitted=time.time(),mode='production' if n['stage']=='queued' else 'recheck',token_usage=None)
    s['jobs'][k]=j
    if batch:
        s['events'].append(dict(task=k,action='submit',ts=time.time()))
    else:
        record(c,s,k,'submit')
    return dict(duplicate=False,stage='queued',source=str(f),sha256=h)

def approved(o,t,j):
    import strict_check
    try:
        cfg=strict_check.policy(o)
        matches=[a for a in cfg['approved'] if a.get('task')==t['id'] and a.get('frozen_types')
             and a.get('module')==t['module'] and a.get('targets')==t['targets'] and
             a.get('sha256')==j['sha256'] and a.get('source')==j['source']]
        return len(matches)==1
    except (OSError,ValueError,RuntimeError,KeyError): return False

def once(c,tasks,g):
    import writer_engine
    o=Path(c['out'])
    with lock(o/'.queue15.lock'):
        if stopped(c): return dict(stopped=True,dispatched=False)
        s=state(c)
        need(not any(j['stage']=='running' for j in s['jobs'].values()),'reconcile interrupted attempt')
        waiting=[]
        for k,t in tasks.items():
            j=s['jobs'].get(k)
            if not j or j['stage']!='queued': continue
            if not eligible(t,g,s) or digest(j['source'])!=j['sha256']:
                j['stage']='contract'
                record(c,s,k,'contract')
                continue
            if not approved(o,t,j):
                waiting.append(k)
                continue
            break
        else: return dict(idle=True,awaiting_policy=waiting)
        if stopped(c): return dict(stopped=True,dispatched=False)
        spec=dict(project_root=str(o),task=k,module=t['module'],source=j['source'],sha256=j['sha256'],
            version=c['version'],targets=t['targets'],lean_path=t['lean_path'],timeout=t.get('timeout',120),
            out=str(o/('verify15-'+secrets.token_hex(12))))
        j.update(stage='running',started=time.time(),out=spec['out'])
        record(c,s,k,'running')
    try:
        r=writer_engine.execute(spec)
        kind=r['kind']
        need(kind in ('pass','math','infra','contract','audit','stopped','unknown'),'bad verdict')
        if kind=='pass':
            receipt=r['receipt']
            path=Path(receipt['receipt'])
            need(r['ok'] is True and receipt['ok'] is True and receipt['declaration_verified'] is True
                 and all(receipt[x]==spec[x] for x in ('task','module','version','source','targets','sha256'))
                 and receipt['actual_sha256']==digest(spec['source'])==spec['sha256']
                 and path.resolve().is_relative_to(o) and read(path)==receipt,'receipt drift')
            j.update(receipt=str(path),receipt_sha256=digest(path))
    except Exception as exc:
        kind='infra'
        r=dict(ok=False,kind=kind,first_error=str(exc)[:600],attempts=[])
    with lock(o/'.queue15.lock'):
        s=state(c)
        need(s['jobs'][k]=={x:v for x,v in j.items() if x not in ('receipt','receipt_sha256')},'attempt drift')
        j.update(stage=kind,finished=time.time(),result=r)
        s['jobs'][k]=j
        record(c,s,k,kind)
        return dict(task=k,stage=kind,first_error=r.get('first_error'),model_retry=can_retry(tasks[k],j) and not stopped(c),
            next=[] if stopped(c) else next_tasks(tasks,g,s),promoted=False)

def run(c,a,p,config_path=None):
    w,o=roots(c)
    if a=='stop':
        need(identity(c,p,'manager'),'manager required')
        # Serialize the stop with the durable claim, never with the engine call.
        with lock(o/'.queue15.lock'):
            save(o/'.nero15-stop',dict(ts=time.time(),actor_id=p['actor_id']))
        return dict(stopped=True,drain_inflight=True)
    tasks=manifest(c)
    if a=='result':
        t=tasks[p['task']]
        need(identity(c,p,'manager') or identity(c,p,'experiment_writer') or
             all(t[x]==p[x] for x in ('actor','actor_id','lease')),'wrong owner')
        j=state(c)['jobs'].get(t['id'],dict(stage='unsubmitted'))
        return j if identity(c,p,'manager') or identity(c,p,'experiment_writer') else short(j)
    if a in ('serve','once'):
        need(identity(c,p,'experiment_writer'),'writer required')
        with lock(o/'.service15.lock',False):
            last={}
            while not stopped(c):
                if config_path: need(read(config_path)==c,'configuration changed')
                g=dependency_graph.load(w)
                # Do not convert arbitrary exceptions or a failed gate into success.
                # A persistent stop may have arrived during the read-only snapshot.
                if not admitted(c,g):
                    if stopped(c): break
                    raise ValueError('admission closed')
                need(manifest(c)==tasks,'manifest changed')
                if stopped(c): break
                current_result=once(c,tasks,g)
                if current_result.get('stopped'): break
                last=current_result
                if stopped(c): break
                if a=='once': return last
                if last.get('idle'): time.sleep(2)
            return dict(stopped=True,last=last)
    g=dependency_graph.load(w)
    s=state(c)
    if a=='status':
        ok=admitted(c,g)
        return dict(enabled=ok,stopped=stopped(c),project=c['project'],version=c['version'],
            seq=g['seq'],stages=Counter(j['stage'] for j in s['jobs'].values()),
            ready=next_tasks(tasks,g,s) if ok else [],promoted=False)
    need(a in ('packet','submit','packets','submit_batch') and admitted(c,g),'admission closed')
    many=a in ('packets','submit_batch')
    items=p['items'] if many else [p]
    need(type(items)==list and 1<=len(items)<=128 and len({x['task'] for x in items})==len(items),'empty, oversized or duplicate batch')
    need(len({(x['actor'],x['actor_id']) for x in items})==1,'mixed batch identity')
    for x in items:
        t=tasks[x['task']]
        need(all(t[key]==x[key] for key in ('actor','actor_id','lease')),'wrong owner')
    results=[]
    if a in ('packet','packets'):
        import task_packet
        ready=set(next_tasks(tasks,g,s))
        for x in items:
            t=tasks[x['task']]
            need(t['id'] in ready,'not ready')
            j=s['jobs'].get(t['id'])
            r=task_packet.make(dict(t,first_error=short(j).get('first_error')) if j else t)
            if r['route'] in ('strict','final'): r.update(fallback='native14',ready=False,reason='separate frozen workflow')
            if j: r['retry_of']=j['sha256']
            results.append(r)
    else:
        with lock(o/'.queue15.lock'):
            need(not stopped(c),'stopped')
            s=state(c)
            for x in items:
                r=enqueue(c,x,tasks[x['task']],g,s,batch=many)
                if many: need(not r['duplicate'],'already submitted in previous batch')
                results.append(r)
            if many:
                need(not stopped(c) and manifest(c)==tasks,'batch interrupted')
                save(o/'queue15.json',s)
    return dict(items=results) if many else results[0]

def main(argv):
    try:
        need(len(argv) in (2,3),'CONFIG ACTION [INPUT.json]')
        print(json.dumps(run(read(argv[0]),argv[1],read(argv[2]) if len(argv)==3 else {},argv[0]),ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps(dict(error=str(exc))),file=sys.stderr)
        return 2
