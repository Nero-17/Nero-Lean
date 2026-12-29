"""One-shot private worker interface. Never starts, approves or reviews jobs."""
import contextlib,hashlib,time
import io
import json
import os
import re
import stat
import sys
from pathlib import Path

import writer_api
import task_packet

_ID = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,199}')
_SHA = re.compile(r'[0-9a-f]{64}')
_STAGES = ('unsubmitted','queued','running','pass','math','infra','contract','audit','stopped')


def require(ok):
    if not ok:
        raise ValueError('invalid request')


def unique(pairs):
    d={}
    for k,v in pairs:
        require(k not in d)
        d[k]=v
    return d


def read_file(path,private=False):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        st=os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode))
        if private:
            require(not st.st_mode & 0o077 and st.st_uid==os.geteuid())
        return json.load(f,object_pairs_hook=unique)


def clean(reply,action,key):
    out={'id':key}
    if action=='packet':
        require(reply['id']==key)
        if reply['ready'] is not True:
            return dict(out,status='native14' if reply.get('fallback')=='native14' else 'blocked')
        if not reply['model_required']:
            return dict(out,status='no_model')
        packet=reply['packet']
        require(packet['id']==key)
        out={k:packet[k] for k in task_packet._FIELDS if k in packet}
        for k,v in out.items():
            if k in ('context','predecessors','hints'):
                require(isinstance(v,list))
                task_packet._many(v)
            else:
                task_packet._text(v)
        require('target' in out)
        if 'retry_of' in reply:
            require(_SHA.fullmatch(reply['retry_of']))
            out['retry_of']=reply['retry_of']
    else:
        require(reply['stage'] in _STAGES)
        out['stage']=reply['stage']
        if 'sha256' in reply:
            require(_SHA.fullmatch(reply['sha256']))
            out['sha256']=reply['sha256']
        if reply.get('duplicate') is True:
            out['duplicate']=True
        if reply['stage']=='math' and reply.get('first_error'):
            packet=task_packet.make(dict(id='repair', target='T',
                                      first_error=reply['first_error']))['packet']
            if packet.get('first_error'):
                out['first_error']=packet['first_error']
    return out


def dispatch(worker,config,action,items):
    require(action in ('packet','submit','result'))
    require(0<len(items)<=64 and isinstance(worker['tasks'],dict))
    result=[]
    for key,entry in items.items():
        valid=isinstance(key,str) and _ID.fullmatch(key) and key in worker['tasks']
        try:
            require(valid)
            lease=worker['tasks'][key]
            require(isinstance(lease,str) and lease)
            p=dict(task=key,actor=worker['actor'],actor_id=worker['actor_id'],lease=lease)
            if action=='submit':
                if isinstance(entry,str):
                    entry={'body':entry}
                require(isinstance(entry,dict) and set(entry)<= {'body','previous_sha'})
                require(isinstance(entry['body'],str) and 0<len(entry['body'].encode())<=65536
                        and entry['body'].strip())
                p['body']=entry['body']
                if 'previous_sha' in entry:
                    require(_SHA.fullmatch(entry['previous_sha']))
                    p['retry_of']=entry['previous_sha']
            with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                reply=writer_api.run(config,action,p)
                out=clean(reply,action,key)
            # Prevent a diagnostic or malformed packet from echoing a private lease.
            for secret in worker['tasks'].values():
                require(isinstance(secret,str) and secret and
                        not any(secret==value or (len(secret)>=6 and secret in value)
                                for value in strings(out)))
            result.append(out)
        except Exception:
            result.append({'id':key if valid else None,'status':'rejected'})
    return result


def strings(value):
    if isinstance(value,dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value,list):
        yield from value
    elif isinstance(value,str):
        yield value


def _safe(row,worker,config,tasks):
    secrets=[worker['actor_id'],*worker['tasks'].values(),*config['worker_ids'].values(),
             config['manager_id'],config['writer_id'],config['experiment_writer_id'],
             *(t['lease'] for t in tasks.values())]
    for text in strings(row):
        task_packet._text(text)
        require(not any(text==x or (len(x)>=6 and x in text) for x in secrets if x))
    return row


def _owner(worker,config,tasks,key):
    t=tasks[key]
    require(t['actor']==worker['actor'] and t['actor_id']==worker['actor_id']
            and t['lease']==worker['tasks'][key] and t['expires']>time.time())
    return dict(task=key,actor=t['actor'],actor_id=t['actor_id'],lease=t['lease'])


def _submit(worker,c,tasks,key,entry):
    p=_owner(worker,c,tasks,key)
    require(isinstance(entry,dict) and set(entry)<={'body','previous_sha'})
    p['body']=entry['body']
    if 'previous_sha' in entry:
        require(_SHA.fullmatch(entry['previous_sha']))
        p['retry_of']=entry['previous_sha']
    expected=hashlib.sha256(task_packet.wrap(tasks[key],p['body']).encode()).hexdigest()
    for i in range(2):
        try:
            r=writer_api.run(c,'submit',p)
            break
        except TimeoutError:
            # Read back before one identical retry. Never substitute a new request.
            r=writer_api.run(c,'result',_owner(worker,c,tasks,key))
            if r.get('sha256')==expected:
                r=dict(r,duplicate=True)
                break
            if i or writer_api.stopped(c) or r['stage']!='unsubmitted':
                raise
    require(r['sha256']==expected and r['stage']!='unsubmitted')
    return _safe(clean(r,'submit',key),worker,c,tasks)


def _offer(worker,c,tasks,o,cursor,prior,submitted):
    # A per-worker delivery cursor, never a lease, start event, approval or signed receipt.
    with writer_api.lock(o/'.queue15.lock',False):
        if writer_api.stopped(c):
            return {'status':'stopped'}
        status=writer_api.run(c,'status',{})
        require(status['enabled'] and tasks==writer_api.manifest(c))
        ready=set(status['ready'])
        jobs=writer_api.state(c)['jobs']
        if submitted:
            require(jobs[submitted['id']]['sha256']==submitted['sha256'])
        old=prior.get('active')
        keys=list(worker['tasks'])
        if old and old in keys and old in ready:
            keys.remove(old)
            keys.insert(0,old)
        if submitted and submitted.get('duplicate') and prior.get('after')==submitted['sha256']:
            # Replaying a response must never consume another task.
            keys=[old] if old and old in keys else []
        bad=False
        for k in keys:
            if k not in ready:
                continue
            try:
                p=_owner(worker,c,tasks,k)
                reply=writer_api.run(c,'packet',p)
                if not reply['ready'] or not reply['model_required']:
                    continue
                packet=_safe(clean(reply,'packet',k),worker,c,tasks)
                if 'retry_of' in packet:
                    require(jobs[k]['stage']=='math' and packet['retry_of']==jobs[k]['sha256'])
                fresh=writer_api.run(c,'status',{})
                require(fresh['enabled'] and k in fresh['ready'])
            except (ValueError,KeyError,TypeError):
                bad=True
                continue
            if writer_api.stopped(c):
                return {'status':'stopped'}
            revision=packet.get('retry_of')
            same=old==k and prior.get('revision')==revision
            new=dict(active=k,revision=revision,after=submitted['sha256'] if submitted else prior.get('after'))
            if new!=prior:
                writer_api.save(cursor,new)
            if writer_api.stopped(c):
                return {'status':'stopped'}
            return dict(status='redelivered' if same else 'ready',packet=packet)
        if writer_api.stopped(c):
            return {'status':'stopped'}
        if submitted and not bad and not submitted.get('duplicate'):
            writer_api.save(cursor,dict(active=None,revision=None,after=submitted['sha256']))
        return {'status':'blocked' if bad else 'no_ready'}


def advance(worker,c,key=None,entry=None):
    response={}
    try:
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            _,o=writer_api.roots(c)
            if writer_api.stopped(c):
                return {'status':'stopped'}
            tasks=writer_api.manifest(c)
            actor=worker['actor']
            require(actor in c['workers'] and c['worker_ids'][actor]==worker['actor_id']
                    and actor not in (c['manager'],c['writer'],c['experiment_writer'])
                    and worker['actor_id'] not in (c['manager_id'],c['writer_id'],c['experiment_writer_id']))
            require(isinstance(worker['tasks'],dict) and worker['tasks'] and all(
                k in tasks and t==tasks[k]['lease'] and tasks[k]['actor']==actor
                and tasks[k]['actor_id']==worker['actor_id'] for k,t in worker['tasks'].items()))
            stamp=hashlib.sha256(json.dumps([c['manifest_sha256'],c['handoff_sha256'],
                                             actor,worker['actor_id']]).encode()).hexdigest()
            d=o/'.batch_worker'
            d.mkdir(mode=0o700,exist_ok=True)
            require(d.resolve()==d and d.stat().st_uid==os.geteuid() and not d.stat().st_mode&0o077)
            cursor=d/(stamp+'.json')
            with writer_api.lock(d/(stamp+'.lock'),False):
                require(writer_api.run(c,'status',{})['enabled'])
                if key is not None:
                    response['submission']=_submit(worker,c,tasks,key,entry)
                prior=read_file(cursor) if cursor.exists() else {}
                response.update(_offer(worker,c,tasks,o,cursor,prior,response.get('submission')))
    except Exception as exc:
        response['status']='retry' if isinstance(exc,OSError) or 'submission' in response else 'rejected'
        try:
            if writer_api.stopped(c): response['status']='stopped'
        except Exception:
            pass
    return response


def main(argv):
    try:
        path,cmd,*args=argv
        require(cmd in ('pull','submit','submit-many','result','next','submit-next'))
        worker=read_file(path,True)
        require(Path(worker['config']).is_absolute())
        config=read_file(worker['config'])
        if cmd in ('next','submit-next') or (cmd=='pull' and not args):
            if cmd=='submit-next':
                require(len(args)==1 or (len(args)==3 and args[1]=='--previous-sha'))
                raw=sys.stdin.buffer.read(65537)
                require(0<len(raw)<=65536)
                entry={'body':raw.decode('utf8')}
                if len(args)==3: entry['previous_sha']=args[2]
                row=advance(worker,config,args[0],entry)
            else:
                require(not args)
                row=advance(worker,config)
            print(json.dumps(row,ensure_ascii=False))
            return int(row['status'] not in ('ready','redelivered','no_ready'))
        if cmd in ('pull','result'):
            require(args and len(args)==len(set(args)))
            items=dict.fromkeys(args)
            action='packet' if cmd=='pull' else 'result'
        else:
            raw=sys.stdin.buffer.read(4194305)
            require(len(raw)<=4194304)
            action='submit'
            if cmd=='submit':
                require(len(args)==1 or (len(args)==3 and args[1]=='--previous-sha'))
                entry={'body':raw.decode('utf8')}
                if len(args)==3:
                    entry['previous_sha']=args[2]
                items={args[0]:entry}
            else:
                require(not args)
                items=json.loads(raw,object_pairs_hook=unique)
                require(isinstance(items,dict))
        rows=dispatch(worker,config,action,items)
        print(json.dumps({'items':rows},ensure_ascii=False))
        return int(any(r.get('status') in ('blocked','rejected','native14') for r in rows))
    except Exception:
        print('{"status":"invalid_request"}')
        return 2


if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
