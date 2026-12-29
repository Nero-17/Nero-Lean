"""Private, read-only batch feedback for frozen V15.1 projects."""
from pathlib import Path
import sys,re,time,math,json,io,contextlib
import batch_worker as client
import writer_api,task_packet,writer_engine

# Strip only the diagnostic's origin. Never echo arbitrary log context or paths.
_PREFIX=re.compile(r'^(?:[^\r\n]*?\.lean:)?(\d{1,7}):(\d{1,7}):\s*error(?:\(lean\.[A-Za-z0-9_.]+\))?:\s*')
_PRIVATE=re.compile(r'[/\\@]|(?:https?|ssh|file):|\b(?:token|secret|authorization|private|password|passwords|passwd|cookie|bearer|lease|session|credentials?|actor_id|api[_-]?key|access[_-]?key|ssh|oauth|github|sk-[\w-]+)\b|[A-Za-z0-9_-]{32,}|[\x00-\x1f\x7f]|[\u200b-\u200f\u202a-\u202e\u2066-\u2069]',re.I)

def safe_error(raw,worker,c,tasks):
    try:
        if not isinstance(raw,str) or not raw.strip(): return None
        line=raw.strip().splitlines()[0].strip()
        match=_PREFIX.match(line)
        loc=''
        if match:
            line=line[match.end():].strip()
            loc=match[1]+':'+match[2]+' '
        elif line.startswith('error:'): line=line[6:].strip()
        if line=='failed to prove positivity/nonnegativity/nonzeroness':
            line='failed to prove positivity, nonnegativity or nonzeroness'
        if not line or _PRIVATE.search(line) or not writer_engine._MATH.search(line.lower()): return None
        for x in [worker['actor'],c['manager'],c['writer'],c['experiment_writer'],*c['workers']]:
            if x and (x==line or len(x)>=5 and x in line): return None
        return client._safe(loc+line[:240],worker,c,tasks)
    except Exception:
        return None

def require(ok):
    if not ok: raise ValueError('invalid input')

def verified(o,c,t,j):
    r=j['result']
    a=r['attempts'][-1]
    receipt=r['receipt']
    ok=j['stage']=='pass'
    require(r['ok'] is ok and a['kind']==r['kind']==j['stage'] and
        receipt['ok'] is ok and receipt['version']==c['version'] and receipt['task']==t['id']
        and receipt['module']==t['module'] and receipt['targets']==t['targets']
        and receipt['actual_sha256']==receipt['sha256']==j['sha256']
        and client._SHA.fullmatch(j['sha256']) and j['source']==receipt['source']
        and a['receipt']==receipt['receipt'])
    for path,sha in [(j['source'],j['sha256']),(a['receipt'],a['receipt_sha256'])]:
        f=Path(path)
        require(f.is_absolute() and f.resolve()==f and f.is_relative_to(o) and writer_api.digest(f)==sha)
    require(client.read_file(a['receipt'])==receipt)
    if ok:
        require(j['receipt']==a['receipt'] and j['receipt_sha256']==a['receipt_sha256']
            and receipt['declaration_verified'] is True and receipt['status']=='passed')
    else:
        require(receipt['status']=='failed' and writer_engine.classify(receipt)=='math')
    return receipt

def summarize(worker,c,tasks,ids,s,g,timeout):
    _,o=writer_api.roots(c)
    passed,repair,writer,pending=[],[],[],[]
    for k in ids:
        t=tasks[k]
        j=s['jobs'].get(k,{})
        try:
            client._owner(worker,c,tasks,k)
            require(j['actor']==t['actor'] and j['actor_id']==t['actor_id'])
            stage=j['stage']
            if stage=='pass':
                verified(o,c,t,j)
                passed.append(k)
            elif stage=='math':
                require(writer_api.can_retry(t,j) and writer_api.eligible(t,g,s))
                receipt=verified(o,c,t,j)
                msg=safe_error(receipt['first_error'],worker,c,tasks)
                require(msg and task_packet.make(t)['model_required'])
                repair.append(client._safe(dict(id=k,first_error=msg,retry_of=j['sha256']),worker,c,tasks))
            elif stage in ('queued','running'):
                if stage=='queued' and not writer_api.approved(o,t,j):
                    writer.append(k)
                else: pending.append(k)
            else: writer.append(k)
        except Exception:
            writer.append(k)
    result=dict(status='timeout' if timeout and pending else 'ready',
                passed=dict(count=len(passed),ids=passed),repair=repair,writer=writer,pending=pending)
    result['next']='repair' if repair else 'writer' if writer or pending else 'done'
    return result

def feedback(path,ids,wait=0):
    require(math.isfinite(wait) and 0<=wait<=86400)
    require(1<=len(ids)<=64 and len(set(ids))==len(ids) and all(client._ID.fullmatch(k) for k in ids))
    until=time.monotonic()+wait
    worker=client.read_file(path,True)
    need_path=Path(worker['config'])
    require(need_path.is_absolute())
    c=client.read_file(need_path)
    w,o=writer_api.roots(c)
    if writer_api.stopped(c): return dict(status='stopped',next='stop')
    tasks=writer_api.manifest(c)
    actor=worker['actor']
    require(actor in c['workers'] and c['worker_ids'][actor]==worker['actor_id']
        and actor not in (c['manager'],c['writer'],c['experiment_writer'])
        and worker['actor_id'] not in (c['manager_id'],c['writer_id'],c['experiment_writer_id']))
    for k in ids:
        t=tasks[k]
        require(t['actor']==actor and t['actor_id']==worker['actor_id'] and
                worker['tasks'][k]==t['lease'] and t['lease'])
        client._safe(k,worker,c,tasks)
    while True:
        if writer_api.stopped(c): return dict(status='stopped',next='stop')
        require(client.read_file(path,True)==worker and client.read_file(need_path)==c)
        s=writer_api.state(c)
        pending=False
        for k in ids:
            j=s['jobs'].get(k,{})
            if time.time()>=tasks[k]['expires']: continue
            if j.get('stage')=='running' or (j.get('stage')=='queued' and writer_api.approved(o,tasks[k],j)):
                pending=True
                break
        remaining=until-time.monotonic()
        if not pending or remaining<=0:
            g=writer_api.dependency_graph.load(w)
            if writer_api.stopped(c) or g.get('paused') is True: return dict(status='stopped',next='stop')
            require(writer_api.admitted(c,g) and writer_api.manifest(c)==tasks and client.read_file(need_path)==c
                    and client.read_file(path,True)==worker)
            row=summarize(worker,c,tasks,ids,writer_api.state(c),g,wait>0 and remaining<=0)
            if writer_api.stopped(c): return dict(status='stopped',next='stop')
            return row
        time.sleep(min(remaining,0.5))

def main(argv):
    try:
        args=list(argv)
        wait=0
        if '--wait' in args:
            i=args.index('--wait')
            wait=float(args[i+1])
            del args[i:i+2]
        path,*ids=args
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            row=feedback(path,ids,wait)
        print(json.dumps(row,ensure_ascii=False))
        return {'timeout':1,'stopped':1}.get(row['status'],0)
    except Exception:
        print('{"status":"rejected","next":"writer"}')
        return 2
if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
