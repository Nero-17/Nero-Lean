"""Read-only frozen experiment projection for the trusted manager/experiment writer.
The caller supplies authenticated identity, never worker credentials. A projection
is neither delivery nor acceptance. Workers submit independently via context_worker.
"""
import json, sys, re, hashlib
from pathlib import Path
import writer_api, dependency_graph, task_packet, packed_context, batch_worker

def check(condition):
    if not condition:
        raise ValueError('prefill unavailable')

def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()

def project(c, req):
    check(set(req)=={'actor','actor_id','worker','worker_id','version','manifest_sha256','ids'})
    check(writer_api.identity(c,req,'manager') or writer_api.identity(c,req,'experiment_writer'))
    check(req['version']==c['version'] and req['manifest_sha256']==c['manifest_sha256'])
    check(req['worker'] in c['workers'] and c['worker_ids'][req['worker']]==req['worker_id'])
    keys=req['ids']
    check(type(keys)==list and 1<=len(keys)<=64 and len(set(keys))==len(keys))
    work,out=writer_api.roots(c)
    check(not writer_api.stopped(c))
    graph=dependency_graph.load(work)
    check(writer_api.admitted(c,graph))
    tasks=writer_api.manifest(c)
    raw=Path(c['manifest_file']).read_bytes()
    check(hashlib.sha256(raw).hexdigest()==req['manifest_sha256'])
    frozen=json.loads(raw,object_pairs_hook=batch_worker.unique)
    check(isinstance(frozen['arm'],str) and frozen['arm'].strip())
    if 'input_sha256' in frozen:
        check(re.fullmatch('[a-f0-9]{64}',frozen['input_sha256']))
    state=writer_api.state(c)
    ready=set(writer_api.next_tasks(tasks,graph,state))
    hidden=[*c['workers'],*c['worker_ids'].values(),*(t['lease'] for t in tasks.values())]
    for role in ('manager','writer','experiment_writer'):
        hidden.extend([c[role],c[role+'_id']])
    rows=[]
    for k in keys:
        check(k in ready and k not in state['jobs'])
        t=tasks[k]
        check(t['actor']==req['worker'] and t['actor_id']==req['worker_id'])
        check(t.get('experimental') is True and t['route'] in ('direct','batch'))
        check(not any(t.get(x) for x in ('has_draft','existing_source','first_error','old_sha256','body','answer','proof','solution')))
        check(t.get('blind',True) is True and t.get('approved',True) is True)
        check(all(field+'_sha256' not in t or sha(t[field])==t[field+'_sha256'] for field in ('prefix','suffix','target')))
        reply=task_packet.make(t)
        check(reply['ready'] and reply['model_required'] and reply['route'] in ('direct','batch'))
        row=batch_worker.clean(reply,'packet',k)
        check(set(row)<={'id','target','predecessors','context','hints'})
        for text in batch_worker.strings(row):
            check(not any(text==s or (len(s)>=6 and s in text) for s in hidden if s))
            if text is row['target']:
                text=re.sub(r':=\s*by\s*$', '', text)
            check(not re.search(r'(?i)\b(?:by|sorry|admit|exact|apply|rfl|proof|solution|answer)\b|--|/-|-/|\\',text))
        rows.append(row)
    bundle=packed_context.pack(rows)
    check(packed_context.unpack(bundle)==rows)
    contexts=list(dict.fromkeys(packed_context.context_digest(r['context']) for r in rows if r.get('context')))
    fresh=dependency_graph.load(work)
    check(writer_api.admitted(c,fresh) and fresh['seq']==graph['seq'] and tasks==writer_api.manifest(c))
    current=writer_api.state(c)
    check(set(keys).isdisjoint(current['jobs']) and set(keys)<=set(writer_api.next_tasks(tasks,fresh,current)))
    check(not writer_api.stopped(c))
    return dict(status='ready',next='submit',packet=bundle,**({'contexts':contexts} if contexts else {}))

def main(args):
    try:
        check(len(args)==1)
        f=Path(args[0])
        check(f.is_absolute() and f.resolve()==f and f.is_file())
        raw=f.read_bytes()
        c=json.loads(raw,object_pairs_hook=batch_worker.unique)
        req=json.loads(sys.stdin.buffer.read(65537),object_pairs_hook=batch_worker.unique)
        result=project(c,req)
        check(f.read_bytes()==raw and not writer_api.stopped(c))
        print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
    except Exception:
        print('{"status":"blocked"}')
        return 1
    return 0

if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
