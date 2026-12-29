"""V18 worker. Use the original worker lock, queue and strict submission path."""
import contextlib,io,json,sys
from pathlib import Path
import repair_worker as v
from repair_worker import old,require,writer_api,auth,packet_preflight,FORMAT
import hashlib,os

def snapshot(w,c,tasks,ids):
    jobs=writer_api.state(c)['jobs']
    readback=[]
    for k in ids:
        old._owner(w,c,tasks,k)
        if k not in jobs: continue
        j=jobs[k]
        require(j['actor']==w['actor'] and j['actor_id']==w['actor_id'])
        require(writer_api.digest(j['source'])==j['sha256'])
        row=old.clean(writer_api.short(j),'submit',k)
        row.pop('first_error',None)
        require(row['sha256']==j['sha256'])
        readback.append(old._safe(row,w,c,tasks))
    return readback

def pull(w,c,tasks,ids,o,receipts):
    import strategy_selector
    with writer_api.lock(o/'.queue15.lock',False):
        initial=v.offer(w,c,tasks,ids,'pull')
        prior=snapshot(w,c,tasks,ids)
    packet=initial.get('packet',{})
    rows=[dict(packet.get('shared',{}),**x) for x in packet.get('items',[])]
    if rows:
        keys={x['id'] for x in rows}
        plan=strategy_selector.plan(rows)
        probe,model=plan['probe'],plan['model']
        require(isinstance(probe,dict) and isinstance(model,list) and len(set(model))==len(model))
        require(set(probe).isdisjoint(model) and set(probe)|set(model)==keys)
        for k,body in probe.items():
            require(isinstance(body,str) and body.strip())
            old.task_packet.wrap(tasks[k],body)
        for k,body in probe.items():
            if writer_api.stopped(c): return dict(status='stopped',next='stop')
            try:
                row=old._submit(w,c,tasks,k,dict(body=body))
                receipts.append({x:row[x] for x in ('id','stage','sha256','duplicate') if x in row})
            except (OSError,ValueError,KeyError,TypeError) as exc:
                receipts.append(dict(id=k,stage='retry' if isinstance(exc,OSError) else 'rejected'))
        with writer_api.lock(o/'.queue15.lock',False):
            if probe:
                remaining=[k for k in ids if k in model or k in initial.get("writer",[])]
                initial=(v.offer(w,c,tasks,remaining,'pull') if remaining else
                         dict(status='submitted',next='wait'))
                if any(x['stage'] in ('retry','rejected') for x in receipts):
                    initial.update(status='partial',next='reconcile')
            fresh=writer_api.run(c,'status',{})
            require(fresh['enabled'] and writer_api.manifest(c)==tasks)
            require(all(row['id'] in fresh['ready'] for row in initial.get('packet',{}).get('items',[])))
            for k in ids: old._owner(w,c,tasks,k)
    if prior: initial['readback']=prior
    return initial

def execute(w,c,action,items):
    if action not in ('pull','repair'): return v.execute(w,c,action,items)
    receipts=[]
    try:
        require(isinstance(items,dict) and 1<=len(items)<=64 and set(items)<=w['tasks'].keys())
        _,o=writer_api.roots(c)
        if writer_api.stopped(c): return dict(status='stopped',next='stop')
        tasks=writer_api.manifest(c)
        auth(w,c,tasks)
        for k in items:
            require(old._ID.fullmatch(k))
            old._owner(w,c,tasks,k)
            old._safe(k,w,c,tasks)
        d=o/'.batch_worker'
        d.mkdir(mode=0o700,exist_ok=True)
        require(d.resolve()==d and d.stat().st_uid==os.geteuid() and not d.stat().st_mode&0o077)
        stamp=hashlib.sha256(json.dumps([c['manifest_sha256'],c['handoff_sha256'],w['actor'],w['actor_id']]).encode()).hexdigest()
        with writer_api.lock(d/(stamp+'.lock'),False):
            if action=='pull':
                result=pull(w,c,tasks,list(items),o,receipts)
            else:
                with writer_api.lock(o/'.queue15.lock',False):
                    result=v.offer(w,c,tasks,list(items),'repair')
                    jobs=writer_api.state(c)['jobs']
                    for row in result.get('packet',{}).get('items',[]):
                        k=row['id']
                        job=jobs[k]
                        require(job['sha256']==row['previous_sha'])
                        source=Path(job['source']).read_bytes()
                        require(hashlib.sha256(source).hexdigest()==row['previous_sha'])
                        task=tasks[k]
                        source=source.decode()
                        body=source[len(task['prefix']):len(source)-len(task.get('suffix',''))]
                        require(old.task_packet.wrap(task,body)==source)
                        if len(body.encode())<=512:
                            row['previous_body']=old._safe(body,w,c,tasks)
                    require(writer_api.run(c,'status',{})['enabled'] and writer_api.manifest(c)==tasks)
                    for k in items: old._owner(w,c,tasks,k)
            if writer_api.stopped(c): result=dict(status='stopped',next='stop')
    except Exception as exc:
        retry=bool(receipts) or isinstance(exc,OSError)
        result=dict(status='retry' if retry else 'rejected',next='reconcile' if retry else 'review')
        try:
            if writer_api.stopped(c): result=dict(status='stopped',next='stop')
        except Exception: pass
    if receipts: result['submitted']=receipts
    return result

def main(argv):
    try:
        if argv[:1]==['preflight']:
            return packet_preflight.main(argv[1:])
        path,action,*ids=argv
        w=old.read_file(path,True)
        require(Path(w['config']).is_absolute())
        c=old.read_file(w['config'])
        if action=='submit':
            require(not ids)
            raw=sys.stdin.buffer.read(4194305)
            require(0<len(raw)<=4194304)
            items=json.loads(raw,object_pairs_hook=old.unique)
        else:
            require(len(set(ids))==len(ids))
            items=dict.fromkeys(ids)
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            r=execute(w,c,action,items)
        print(json.dumps(r,ensure_ascii=False,separators=(',',':')))
        return int(r['status'] not in ('ready','no_ready','submitted'))
    except Exception:
        print('{"status":"invalid_request","next":"review"}')
        return 2

if __name__=='__main__': sys.exit(main(sys.argv[1:]))
