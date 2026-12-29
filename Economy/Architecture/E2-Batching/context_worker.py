"""Private batch worker. V15.1 owns admission, leases, queue and verification."""
import sys,os,io,contextlib,json,hashlib
from pathlib import Path
import batch_worker as old
from batch_worker import require
import writer_api,packed_context,feedback_router

def auth(w,c,tasks):
    a=w['actor']
    require(a in c['workers'] and c['worker_ids'][a]==w['actor_id'] and w['actor_id'])
    for role in ('manager','writer','experiment_writer'):
        require(a!=c[role] and w['actor_id']!=c[role+'_id'])
    require(isinstance(w['tasks'],dict) and w['tasks'])
    for k,l in w['tasks'].items():
        require(k in tasks and tasks[k]['actor']==a and tasks[k]['actor_id']==w['actor_id']
                and l and tasks[k]['lease']==l)

def offer(w,c,tasks,ids,action,known,budget,cache):
    status=writer_api.run(c,'status',{})
    require(status['enabled'] and writer_api.manifest(c)==tasks)
    jobs=writer_api.state(c)['jobs']
    ready=set(status['ready'])
    keys=[k for k in ids if k in ready and (action!='repair' or k in jobs)]
    if action=='submit':
        keys.sort(key=lambda k:k not in jobs)
    if not keys:
        return dict(status='no_ready',next='wait')
    keys=keys[:64]
    payload=[old._owner(w,c,tasks,k) for k in keys]
    replies=writer_api.run(c,'packets',dict(items=payload))['items']
    require(len(replies)==len(keys))
    rows=[]
    for k,r in zip(keys,replies):
        if r.get('ready') is not True or not r.get('model_required'):
            continue
        row=old.clean(r,'packet',k)
        row.pop('first_error',None)
        if k in jobs:
            j=jobs[k]
            require(writer_api.can_retry(tasks[k],j) and j['sha256']==row['retry_of'] and writer_api.digest(j['source'])==j['sha256'])
            msg=feedback_router.safe_error(j['result'].get('first_error'),w,c,tasks)
            if msg: row['first_error']=msg
        else:
            require('retry_of' not in row)
        rows.append(old._safe(row,w,c,tasks))
    if not rows: return dict(status='no_ready',next='wait')
    sent=old.read_file(cache) if cache.exists() else {}
    identity=dict(actor_id=w['actor_id'],version=c['version'])
    ack=None
    if known and known in sent:
        lines=sent[known]
        if packed_context.context_digest(lines)==known:
            ack=dict(identity,ack=dict(identity,sha256=known,context=lines))
    bundle=packed_context.pack(rows,max_bytes=budget,known=ack)
    selected=packed_context.unpack(bundle,ack)
    require(selected==[r for r in rows if r['id'] in {x['id'] for x in selected}])
    fresh=writer_api.run(c,'status',{})
    require(fresh['enabled'] and all(x['id'] in fresh['ready'] for x in selected))
    response=dict(status='ready' if selected else 'oversize',next='submit' if selected else 'review',packet=bundle)
    contexts={}
    for row in selected:
        if row.get('context'):
            lines=list(dict.fromkeys(row['context']))
            contexts[packed_context.context_digest(lines)]=lines
    if contexts:
        if any(k not in sent for k in contexts):
            sent.update(contexts)
            writer_api.save(cache,sent)
        response['contexts']=list(contexts)
    return response

def execute(w,c,action,items,known=None,max_bytes=16384):
    receipts=[]
    try:
        require(action in ('pull','submit','repair') and type(max_bytes) is int and 512<=max_bytes<=16384)
        require(known is None or old._SHA.fullmatch(known))
        require(isinstance(items,dict) and 1<=len(items)<=64 and set(items)<=w['tasks'].keys())
        _,o=writer_api.roots(c)
        if writer_api.stopped(c): return dict(status='stopped',next='stop')
        tasks=writer_api.manifest(c)
        auth(w,c,tasks)
        for k in items: old._owner(w,c,tasks,k)
        d=o/'.batch_worker'
        d.mkdir(mode=0o700,exist_ok=True)
        require(d.resolve()==d and d.stat().st_uid==os.geteuid() and not d.stat().st_mode&0o077)
        stamp=hashlib.sha256(json.dumps([c['manifest_sha256'],c['handoff_sha256'],w['actor'],w['actor_id']]).encode()).hexdigest()
        scope=hashlib.sha256(json.dumps([stamp,c['project'],c['version'],sorted(w['tasks'].items())]).encode()).hexdigest()
        cache=d/(scope+'.contexts16')
        with writer_api.lock(d/(stamp+'.lock'),False):
            require(writer_api.run(c,'status',{})['enabled'])
            if action=='submit':
                for k,val in items.items():
                    if writer_api.stopped(c): break
                    try:
                        entry={'body':val} if isinstance(val,str) else val
                        row=old._submit(w,c,tasks,k,entry)
                        receipts.append({x:row[x] for x in ('id','stage','sha256','duplicate') if x in row})
                    except OSError:
                        receipts.append(dict(id=k,stage='retry'))
                    except (ValueError,TypeError,KeyError):
                        receipts.append(dict(id=k,stage='rejected'))
            if writer_api.stopped(c):
                result=dict(status='stopped',next='stop')
            elif any(r['stage'] in ('rejected','retry') for r in receipts):
                result=dict(status='partial',next='reconcile')
            else:
                with writer_api.lock(o/'.queue15.lock',False):
                    result=offer(w,c,tasks,list(w['tasks'] if action=='submit' else items),action,known,max_bytes,cache)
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
        path,action,*args=argv
        w=old.read_file(path,True)
        require(Path(w['config']).is_absolute())
        c=old.read_file(w['config'])
        opts={}
        ids=[]
        it=iter(args)
        for arg in it:
            if arg in ('--known','--max-bytes'):
                require(arg not in opts)
                opts[arg]=next(it)
            else: ids.append(arg)
        if action=='submit':
            require(not ids)
            raw=sys.stdin.buffer.read(4194305)
            require(0<len(raw)<=4194304)
            items=json.loads(raw,object_pairs_hook=old.unique)
        else:
            require(len(set(ids))==len(ids))
            items=dict.fromkeys(ids)
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            r=execute(w,c,action,items,opts.get('--known'),int(opts.get('--max-bytes',16384)))
        print(json.dumps(r,ensure_ascii=False,separators=(',',':')))
        return int(r['status'] not in ('ready','no_ready'))
    except Exception:
        print('{"status":"invalid_request","next":"review"}')
        return 2

if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
