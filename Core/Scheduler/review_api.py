"""Private experimental coordinator. No promotion or writes to native13."""
import fcntl, hashlib, json, os, secrets, sys, time
from pathlib import Path
from collections import Counter
import dependency_graph, copy

def need(condition, message):
    if not condition:
        raise ValueError(message)

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def read(path):
    return json.loads(Path(path).read_text())

def handoff(c,g):
    try:
        path=Path(c['handoff_file'])
        need(path.is_absolute() and path.resolve().is_relative_to(Path(c['out']).resolve()),'handoff root')
        raw=path.read_bytes()
        need(hashlib.sha256(raw).hexdigest()==c['handoff_sha256'],'handoff digest')
        h=json.loads(raw)
        fields='project version out writer writer_id manager manager_id experiment_writer experiment_writer_id reserved_tasks worker_ids'.split()
        need(all(c[x] and h[x]==c[x] for x in fields),'handoff drift')
        need(all(h[x] is True for x in ('no_old_leases','isolated','confirmed')) and h['native_receipt'],'unconfirmed')
        need(c['writer_id']==g['writer_id'] and set(c['workers'])==set(c['worker_ids']),'legacy identity')
        ids=[c['manager_id'],c['experiment_writer_id'],*c['worker_ids'].values()]
        need(all(ids) and len(set(ids))==len(ids) and c['writer_id'] not in ids,'cross-role identity')
        need(len(set([c['manager'],c['experiment_writer'],*c['workers']]))==len(ids),'cross-role path')
        return True
    except (KeyError,ValueError,TypeError,OSError):
        return False

def gate(c,g):
    return all(c.get(k) is True for k in ('enabled','frozen','authorized','downstream','writer_coordinated')) and (
        80<=c.get('frs_lower',0)<=100 and len(c.get('hard_checks',[]))==6 and
        all(x is True for x in c['hard_checks']) and g.get('paused') is False and
        g.get('admitted') is True and g.get('writer')==c.get('writer') and
        handoff(c,g))

def metrics(events):
    ds=[e for e in events if e['action']=='deliver']
    usage=[e['token_usage'] for e in ds if e.get('token_usage') is not None]
    accepted={e['task'] for e in events if e['action']=='review' and e.get('ok') is True}
    span=events[-1]['ts']-events[0]['ts'] if events else 0
    return dict(rechecks=len({e['task'] for e in ds if e.get('mode')=='recheck'}),production=len({e['task'] for e in ds if e.get('mode')=='production'}),delivered=len({(e['task'],e['sha256']) for e in ds}),accepted=len(accepted),
        verified=len({e['task'] for e in events if e['action']=='verify' and e.get('ok') is True}),
        failures=sum(e.get('ok') is False for e in events),seconds=span,
        accepted_per_hour=len(accepted)*3600/span if span>0 else None,
        measured_tokens=sum(usage) if usage else None,unknown_usage=len(ds)-len(usage),
        total_tokens=sum(usage) if usage and len(usage)==len(ds) else None)

def compare(p):
    a,b=p['v13'],p['v14']
    for key in ('version','input_sha256','resources','criteria','window_seconds'):
        need(a.get(key) and a[key]==b.get(key),'unmatched '+key)
    result={}
    for name,d in [('v13',a),('v14',b)]:
        start=d['start']
        m=metrics([e for e in d['events'] if start<=e['ts']<start+d['window_seconds']])
        m.update(seconds=d['window_seconds'],accepted_per_hour=m['accepted']*3600/d['window_seconds'])
        result[name]=m
    return result

def closure(nodes,k):
    bad={k}
    while True:
        new={x for x,n in nodes.items() if bad.intersection(n['acceptance'])}-bad
        if not new:
            return sorted(bad)
        bad.update(new)

def overlay(graph,s):
    g=copy.deepcopy(graph)
    nodes=g['nodes']
    blocked=set(s.get('gold_isolated',[]))
    for k,t in s['tasks'].items():
        blocked.update(t.get('isolated',[]))
        if k not in nodes: continue
        n=nodes[k]
        n['experiment_stage']=t['stage']
        if t['stage']!='accepted': continue
        try:
            need(n['stage']==t['origin'] and n['module']==t['module'] and
                 n['sha256']==t['old_sha'] and set(n['acceptance'])==set(t['inputs'])
                 and digest(t['source'])==t['sha256'] and digest(t['receipt'])==t['receipt_sha']
                 and read(t['receipt']).get('declaration_verified') is True,'drift')
        except (ValueError,OSError,KeyError):
            blocked.update(closure(nodes,k))
            continue
        n.update(legacy_path=n.get('path'),legacy_sha256=n['sha256'],legacy_stage=n['stage'],
            stage='returned',path=t['source'],sha256=t['sha256'],receipt=t['receipt'],receipt_sha=t['receipt_sha'])
    for k,t in s['tasks'].items():
        if k in nodes and t['stage']=='accepted' and any(x not in nodes or nodes[x]['sha256']!=v for x,v in t['inputs'].items()):
            blocked.update(closure(nodes,k))
    for k in blocked.intersection(nodes):
        nodes[k]['flags'].append('experiment_isolated')
    if blocked or any(t['stage']=='accepted' for t in s['tasks'].values()):
        dependency_graph.refresh(g)
    g['isolated14']=sorted(blocked)
    return g

def gold_conflicts(c,g,r):
    bad=set()
    for i in set(r.get('alerts',[]))|set(r.get('conflicts',{})):
        ids=c.get('gold_map',{}).get(i,[i])
        if not ids or not isinstance(ids,list) or any(x not in g['nodes'] for x in ids):
            return sorted(g['nodes'])
        for x in ids: bad.update(closure(g['nodes'],x))
    return sorted(bad)

def run(c,a,p):
    w,o=Path(c['work']),Path(c['out'])
    need(w.is_absolute() and o.is_absolute() and not o.resolve().is_relative_to(w.resolve())
         and not w.resolve().is_relative_to(o.resolve()),'separate absolute roots required')
    state=o/'experiment14.json'
    need(not state.is_symlink(),'state link')
    def load():
        s=read(state) if state.exists() else dict(project=c['project'],version=c['version'],events=[],tasks={},paused=False)
        need(all(s[k]==c[k] for k in ('project','version')),'experiment mismatch')
        return s
    def snapshot():
        g=dependency_graph.load(w)
        need(all(g[k]==c[k] for k in ('project','version')),'ledger mismatch')
        return g
    if a in ('status','plan','desk','metrics','compare','route','live','reconnect'):
        s=load()
        raw=snapshot()
        g=overlay(raw,s)
        nodes=g['nodes']
        if a=='route':
            available=copy.deepcopy(g)
            for k in s['tasks']:
                if k in available['nodes']: available['nodes'][k]['ready']=False
            return dependency_graph.route(available,limit=p.get('limit',30))
        if a=='live':
            import review_dashboard
            need(c.get('live_enabled') is True,'live disabled')
            root=Path(os.path.commonpath([w.resolve(),o.resolve()]))
            need(root!=Path('/') and root==Path(c['live_root']).resolve(),'live root')
            def current():
                state_now=load()
                return overlay(snapshot(),state_now),state_now['events']
            return review_dashboard.live(o,current,root,port=c.get('port',14140),interval=c.get('interval',15))
        if a=='reconnect':
            return dict(promoted=False,isolated=g['isolated14'],items=[dict(task=k,source=t['source'],
                sha256=t['sha256'],receipt=t['receipt'],inputs=t['inputs'],mode=t['mode'])
                for k,t in s['tasks'].items() if t['stage']=='accepted' and k in nodes and
                nodes[k].get('legacy_stage') and not nodes[k]['flags'] and not nodes[k]['pending']])
        if a=='desk':
            import review_dashboard
            return review_dashboard.render(g,o,s['events'])
        if a=='metrics': return metrics(s['events'])
        if a=='compare': return compare(p)
        if a=='plan':
            isolated={k for t in s['tasks'].values() for k in t.get('isolated',[])}
            return sorted((k for k,n in nodes.items() if n['ready'] and k not in s['tasks'] and k not in isolated),
                          key=lambda k:(-nodes[k]['priority'],k))
        return dict(project=g['project'],version=g['version'],seq=g['seq'],nodes=len(nodes),
            stages=Counter(n['stage'] for n in raw['nodes'].values()),isolated=g['isolated14'],ready=sum(n['ready'] for n in nodes.values()),
            paused=s['paused'],legacy_paused=g.get('paused'),enabled=gate(c,g) and not s['paused'],
            experiments=Counter(t['stage'] for t in s['tasks'].values()),events=len(s['events']),promoted=False)
    need(a in 'claim start deliver verify review release pause resume prepare gold'.split(),'unknown action')
    actor=p['actor']
    identities={**c['worker_ids'],c['manager']:c['manager_id'],c['experiment_writer']:c['experiment_writer_id']}
    need(actor and p.get('actor_id') and identities.get(actor)==p['actor_id'],'unknown actor')
    if a!='pause': need(gate(c,snapshot()),'admission closed')
    o.mkdir(parents=True,exist_ok=True,mode=0o700)
    with os.fdopen(os.open(o/'experiment14.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),'r+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        s=load()
        if a!='pause':
            g=snapshot()
            need(gate(c,g),'admission changed')
            g=overlay(g,s)
            need(not s['paused'] or a=='resume','paused')
        k=p.get('task')
        e=dict(action=a,actor=actor,actor_id=p['actor_id'],task=k,ts=time.time(),project=c['project'],version=c['version'])
        tasks=s['tasks']
        result={}
        if a in ('pause','resume'):
            need(actor==c['manager'],'manager required')
            if a=='resume':
                need(s['paused'] and p.get('user_authorization'),'explicit resume required')
                e['user_authorization']=p['user_authorization']
            s['paused']=a=='pause'
        elif a=='gold':
            import harvest_adapter
            need(actor==c['experiment_writer'],'writer required')
            need(Path(p['spec']['target']).resolve()==o.resolve()/'gold','gold root')
            result=harvest_adapter.run(p['spec'])
            e['alerts']=result.get('alerts',[])
            e['conflicts']=result.get('conflicts',{})
            e['isolated']=gold_conflicts(c,g,result)
            s['gold_isolated']=sorted(set(s.get('gold_isolated',[]))|set(e['isolated']))
        else:
            nodes=g['nodes']
            n=nodes[k]
            t=tasks.get(k)
            if a=='release':
                need(actor==c['manager'] and t and p.get('reconciled') is True and
                    t['stage'] in ('claimed','started','failed','compile_only') and p['lease']==t['lease'],'unsafe release')
                e['released']=tasks.pop(k)
            elif a=='claim':
                need(actor in c['workers'] and not t and n['ready'] and n['stage'] in ('queued','review','verify') and
                    k in c.get('reserved_tasks',[]) and not any(x['worker']==actor and x['stage'] in
                    ('claimed','started') for x in tasks.values()),'not eligible')
                need(not any(k in x.get('isolated',[]) for x in tasks.values()),'isolated')
                mode='production' if n['stage']=='queued' else 'recheck'
                if mode=='recheck': need(n['sha256'] and digest(n['path'])==n['sha256'],'old source changed')
                e['mode']=mode
                tasks[k]=dict(origin=n['stage'],old_sha=n['sha256'],mode=mode,worker=actor,worker_id=p['actor_id'],handoff=c['handoff_sha256'],lease=secrets.token_hex(16),stage='claimed',seq=g['seq'],
                    inputs={x:nodes[x]['sha256'] for x in n['acceptance']},module=n['module'])
                result=tasks[k]
            else:
                need(t and t['handoff']==c['handoff_sha256'] and p['lease']==t['lease'] and n['ready'] and n['stage']==t['origin'] and n['sha256']==t['old_sha']
                    and k in c.get('reserved_tasks',[]) and t['module']==n['module'] and
                    t['inputs']=={x:nodes[x]['sha256'] for x in n['acceptance']},'stale lease or inputs')
                need(not any(k in x.get('isolated',[]) for x in tasks.values()),'isolated')
                e['mode']=t['mode']
                if a in ('start','prepare','deliver'):
                    need(actor==t['worker'] and p['actor_id']==t['worker_id'] and t['stage']==('claimed' if a=='start' else 'started'),'invalid transition')
                    if a=='start':
                        need(p.get('evidence'),'start evidence required')
                        e['evidence']=p['evidence']
                        t['stage']='started'
                    elif a=='prepare':
                        import assembly_plan
                        need(t['mode']=='production','recheck may not rewrite')
                        frozen=c['assembly'][k]
                        need(frozen['id']==k,'wrong assembly')
                        trusted=[dict(c['declarations'][x],id=x,version=g['version'],sha256=nodes[x]['sha256'],
                            status='accepted',depends_on=nodes[x]['acceptance']) for x in t['inputs']
                            if x in c.get('declarations',{}) and nodes[x]['stage']=='returned' and
                            not nodes[x]['flags'] and not nodes[x]['pending']]
                        result=assembly_plan.backfill(frozen,trusted)
                        t['assembly_sha']=hashlib.sha256(result['source'].encode()).hexdigest() if result['ready'] and result['source'] else None
                    else:
                        src=Path(p['source']).resolve()
                        need(src.is_relative_to(o.resolve()) and src.suffix=='.lean' and digest(src)==p['sha256'],'source mismatch')
                        if t['mode']=='recheck':
                            need(p['sha256']==t['old_sha'],'recheck source changed')
                        elif k in c.get('assembly',{}):
                            need(p['sha256']==t.get('assembly_sha'),'assembly pending or drifted')
                        usage=p.get('token_usage')
                        need(usage is None or (type(usage)==int and usage>=0 and p.get('usage_receipt')),'usage evidence')
                        if usage is not None:
                            origin=Path(p['usage_receipt']).resolve()
                            need(origin.is_relative_to(o.resolve()),'usage receipt root')
                            raw=read(origin)
                            need(raw.get('task')==k and raw.get('sha256')==p['sha256'] and
                                raw.get('total_tokens')==usage and raw.get('request_id') and
                                all(old.get('request_id')!=raw['request_id'] for old in s['events']),'usage mismatch')
                            e.update(request_id=raw['request_id'],usage_sha256=digest(origin))
                        e.update(sha256=p['sha256'],token_usage=usage,usage_receipt=p.get('usage_receipt'))
                        t.update(stage='delivered',source=str(src),sha256=p['sha256'])
                elif a=='verify':
                    import strict_check
                    need(actor==c['experiment_writer'] and t['stage']=='delivered' and digest(t['source'])==t['sha256'],'writer or delivery mismatch')
                    spec=dict(p['spec'],task=k,module=t['module'],version=g['version'],source=t['source'],sha256=t['sha256'])
                    need(Path(spec['project_root']).resolve()==o.resolve(),'verification root')
                    result=strict_check.check(spec)
                    need(result['status'] in ('passed','failed') and all(result[x]==spec[x] for x in
                        ('task','version','module','sha256')) and result['actual_sha256']==t['sha256'],'invalid verifier receipt')
                    need(Path(result['receipt']).resolve().is_relative_to(o.resolve()) and
                        read(result['receipt'])==result and result['ok'] is (result['status']=='passed'),'receipt drift')
                    e.update(ok=result['ok'],receipt=result['receipt'],first_error=result.get('first_error'),sha256=t['sha256'])
                    t.update(stage=('verified' if result.get('declaration_verified') is True else 'compile_only') if e['ok'] else 'failed',receipt=e['receipt'],receipt_sha=digest(e['receipt']))
                else:
                    need(actor==c['manager'] and t['stage']=='verified' and digest(t['source'])==t['sha256']
                        and digest(t['receipt'])==t['receipt_sha'] and type(p['ok'])==bool and p.get('evidence'),'review evidence')
                    e.update(ok=p['ok'],evidence=p['evidence'],sha256=t['sha256'])
                    t['stage']='accepted' if e['ok'] else 'failed'
                if t['stage']=='accepted':
                    updated=overlay(snapshot(),s)
                    after=updated['nodes']
                    need(k in after and after[k].get('legacy_stage') and not after[k]['flags'] and
                        not after[k]['pending'],'stale acceptance')
                    e['unlocked']=sorted(x for x,n2 in after.items() if n2['ready'] and x in nodes and not nodes[x]['ready'])
                    e['reconnect']=dict(task=k,inputs=t['inputs'],sha256=t['sha256'],receipt=t['receipt'])
                if t['stage']=='failed':
                    t['isolated']=e['isolated']=closure(nodes,k)
        s['events'].append(e)
        tmp=o/('experiment14.'+secrets.token_hex(12))
        with tmp.open('x') as f:
            json.dump(s,f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,state)
        return dict(event=e,result=result,promoted=False)

def main(argv):
    try:
        need(len(argv) in (2,3),'CONFIG ACTION [INPUT.json]')
        print(json.dumps(run(read(argv[0]),argv[1],read(argv[2]) if len(argv)==3 else {}),ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps(dict(error=str(exc))),file=sys.stderr)
        return 2
