"""Bounded parallel dispatch for isolated queues. Never signs or promotes receipts."""
import hashlib, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import writer_api
from writer_api import need, read, lock

def metric(out, c, result, entered, acquired, finished, native):
    # A completed verification must never be resubmitted because telemetry failed.
    try:
        row = dict(entered=entered, acquired=acquired, finished=finished,
                   lock_wait_s=acquired-entered, once_s=finished-acquired,
                   task=result.get('task'), stage=result.get('stage'), pid=os.getpid())
        if native and row['task']:
            job = writer_api.state(c)['jobs'][row['task']]
            if job.get('stage') == row['stage'] and job.get('finished',0) >= acquired:
                row.update(sha256=job['sha256'], queue_s=job['started']-job['submitted'],
                           verify_s=job['finished']-job['started'])
        fd=os.open(out/'.batch_lanes-metrics.jsonl',os.O_APPEND|os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'a') as f:
            f.write(json.dumps(row,allow_nan=False)+'\n')
    except Exception as exc:
        print('batch_lanes telemetry unavailable: '+str(exc),file=sys.stderr)

def invoke(c, path, writer, root=None, fn=None):
    entered=time.time()
    _,out=writer_api.roots(c)
    need(writer_api.identity(c,writer,'experiment_writer'),'writer required')
    with lock(out/'.batch_lanes.lock'):
        acquired=time.time()
        need(read(path)==c,'configuration changed')
        if any(os.path.lexists(p/'.batch_lanes-stop') for p in (root,out) if p is not None) or writer_api.stopped(c):
            return dict(stopped=True)
        result=(writer_api.run if fn is None else fn)(c,'once',writer,str(path))
        metric(out,c,result,entered,acquired,time.time(),fn is None)
        return result

def run(plan,action,adapters=None):
    root=Path(plan['root'])
    need(root.is_absolute() and root.resolve()==root and root.is_dir(),'invalid private root')
    flag=root/'.batch_lanes-stop'
    if action=='stop':
        writer_api.save(flag,dict(ts=time.time()))
        return dict(stopped=True,drain_inflight=True)
    if action=='status':
        return dict(stopped=os.path.lexists(flag),lanes=[x['id'] for x in plan['lanes']])
    need(action in ('once','drain'),'invalid action')
    lanes=plan['lanes']
    need(type(lanes)==list and 1<=len(lanes)<=64,'invalid lane count')
    seen=set()
    outputs=[]
    jobs=[]
    for lane in lanes:
        name=lane['id']
        need(re.fullmatch('[A-Za-z0-9_-]{1,80}',name) and name not in seen,'duplicate or invalid lane')
        seen.add(name)
        path=Path(lane['config'])
        need(path.is_absolute() and path.resolve()==path,'invalid config path')
        raw=path.read_bytes()
        need(hashlib.sha256(raw).hexdigest()==lane['sha256'],'config digest mismatch')
        c=json.loads(raw)
        _,out=writer_api.roots(c)
        need(all(not(out.is_relative_to(p) or p.is_relative_to(out)) for p in outputs),'overlapping queues')
        outputs.append(out)
        need(writer_api.identity(c,plan['writer'],'experiment_writer'),'writer required')
        kind=lane.get('adapter','native15')
        fn=None if kind=='native15' else (adapters or {})[kind]
        need(kind=='native15' or callable(fn),'unknown adapter')
        jobs.append((name,c,path,fn))
    def worker(job):
        name,c,path,fn=job
        results=[]
        try:
            while True:
                r=invoke(c,path,plan['writer'],root,fn)
                results.append(r)
                if action=='once' or r.get('idle') or r.get('stopped') or r.get('stage') not in ('pass','math'):
                    break
            return name,dict(results=results)
        except Exception as exc:
            return name,dict(results=results,error=str(exc))
    with lock(root/'.batch_lanes-writer.lock',False), ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return dict(lanes=dict(pool.map(worker,jobs)),promoted=False)

def main(argv):
    try:
        need(len(argv) in (2,3),'PLAN once|drain|status|stop or CONFIG once WRITER.json')
        if len(argv)==3:
            need(argv[1]=='once','only once allowed with writer file')
            path=Path(argv[0])
            result=invoke(read(path),path,read(argv[2]))
        else:
            result=run(read(argv[0]),argv[1])
        print(json.dumps(result,ensure_ascii=False))
        return 2 if any('error' in x for x in result.get('lanes',{}).values()) else 0
    except Exception as exc:
        print(json.dumps(dict(error=str(exc))),file=sys.stderr)
        return 2

if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
