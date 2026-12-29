"""Internal V17 worker. V15.1 owns admission, leases, enqueue and verification."""
import contextlib,hashlib,io,json,os,re,sys
from pathlib import Path
import batch_worker as old
from batch_worker import require
from context_worker import auth
import writer_api,feedback_router,packet_preflight,hint_library

FORMAT='submit stdin JSON {"ID":{"body":"...","previous_sha":"..."}}; omit previous_sha on first submission'

def diagnostic(raw,w,c,tasks):
    if not isinstance(raw,str): return None
    lines=raw.strip().splitlines()[:6]
    if not lines: return None
    first=feedback_router.safe_error(lines[0],w,c,tasks)
    if not first: return None
    kept=[first]
    for line in lines[1:]:
        line=line.strip()
        if not line: continue
        if feedback_router._PRIVATE.search(line) or re.search(r'(?i)\b(?:error|warning|info|trace|theorem|lemma|example|import|exact|apply|sorry|admit|axiom|by)\b',line): break
        if any(x and (x==line or len(x)>=5 and x in line) for x in [*c['workers'],c['manager'],c['writer'],c['experiment_writer']]): break
        try: kept.append(old._safe(line[:240],w,c,tasks))
        except Exception: break
    return '\n'.join(kept)[:600]

def pack(rows):
    # Only factor out fields identical in every item. No prefill or cache.
    base={k:rows[0][k] for k in ('context','predecessors','hints')
          if len(rows)>1 and k in rows[0] and all(x.get(k)==rows[0][k] for x in rows)}
    items=[{k:v for k,v in row.items() if k not in base} for row in rows]
    require([dict(base,**item) for item in items]==rows)
    result=dict(items=items)
    if base: result['shared']=base
    return result

def verified_error(w,c,t,j):
    import writer_engine
    _,o=writer_api.roots(c)
    require(j['actor']==w['actor'] and j['actor_id']==w['actor_id'] and writer_api.can_retry(t,j))
    receipt=feedback_router.verified(o,c,t,j)
    require(j['out']==receipt['out']==j['result']['attempts'][-1]['out'])
    spec=dict(project_root=str(o),task=t['id'],module=t['module'],source=j['source'],sha256=j['sha256'],
              version=c['version'],targets=t['targets'],lean_path=t['lean_path'],timeout=t.get('timeout',120),out=j['out'])
    msg=writer_engine.diagnostic(receipt,spec)
    require(msg and msg==j['result']['first_error'])
    return msg

def offer(w,c,tasks,ids,action):
    status=writer_api.run(c,'status',{})
    require(status['enabled'] and writer_api.manifest(c)==tasks)
    jobs=writer_api.state(c)['jobs']
    ready=set(status['ready'])
    keys=[k for k in ids if k in ready and (k in jobs)==(action=='repair')]
    if not keys: return dict(status='no_ready',next='wait')
    payload=[old._owner(w,c,tasks,k) for k in keys]
    replies=writer_api.run(c,'packets',dict(items=payload))['items']
    require(len(replies)==len(keys))
    rows=[]
    writer=[]
    for k,r in zip(keys,replies):
        if r.get('ready') is not True or not r.get('model_required'):
            writer.append(k)
            continue
        row=old.clean(r,'packet',k)
        row.pop('first_error',None)
        if k in jobs:
            j=jobs[k]
            require(j['actor']==w['actor'] and j['actor_id']==w['actor_id'])
            require(writer_api.can_retry(tasks[k],j) and j['sha256']==row.pop('retry_of') and writer_api.digest(j['source'])==j['sha256'])
            summary=writer_api.short(j)
            require(summary['stage']=='math' and summary['sha256']==j['sha256'])
            try:
                msg=diagnostic(verified_error(w,c,tasks[k],j),w,c,tasks)
            except Exception:
                msg=None
            if not msg:
                writer.append(k)
                continue
            row.update(previous_sha=j['sha256'],first_error=msg)
        else: require('retry_of' not in row)
        rows.append(old._safe(row,w,c,tasks))
    out=dict(status='ready',next='submit',format=FORMAT)
    if rows:
        out['packet']=pack(rows)
        hints=hint_library.hints(rows)
        if hints: out['hints']=old._safe(hints,w,c,tasks)
    if writer: out.update(writer=writer,status='partial',next='writer')
    fresh=writer_api.run(c,'status',{})
    require(fresh['enabled'] and writer_api.manifest(c)==tasks and all(k in fresh['ready'] for k in keys))
    for k in keys: old._owner(w,c,tasks,k)
    return out

def execute(w,c,action,items):
    receipts=[]
    try:
        require(action in ('pull','submit','repair'))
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
            require(writer_api.run(c,'status',{})['enabled'])
            if action=='submit':
                for k,val in items.items():
                    if writer_api.stopped(c): break
                    if isinstance(val,dict) and 'retry_of' in val:
                        receipts.append(dict(id=k,stage='rejected',reason='use previous_sha instead of retry_of'))
                        continue
                    try:
                        entry={'body':val} if isinstance(val,str) else val
                        require(isinstance(entry,dict))
                        if 'previous_sha' in entry:
                            j=writer_api.state(c)['jobs'][k]
                            if j['sha256']==entry['previous_sha']:
                                verified_error(w,c,tasks[k],j)
                            else:
                                # Only identical readback of an already accepted revision.
                                require(j.get('history') and j['history'][-1]['sha256']==entry['previous_sha']
                                        and hashlib.sha256(old.task_packet.wrap(tasks[k],entry['body']).encode()).hexdigest()==j['sha256'])
                        row=old._submit(w,c,tasks,k,entry)
                        receipts.append({x:row[x] for x in ('id','stage','sha256','duplicate') if x in row})
                    except OSError: receipts.append(dict(id=k,stage='retry'))
                    except (ValueError,TypeError,KeyError): receipts.append(dict(id=k,stage='rejected'))
                if any(r['stage'] in ('rejected','retry') for r in receipts):
                    result=dict(status='partial',next='reconcile',format=FORMAT)
                else: result=dict(status='submitted',next='wait')
            else:
                with writer_api.lock(o/'.queue15.lock',False):
                    result=offer(w,c,tasks,list(items),action)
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
