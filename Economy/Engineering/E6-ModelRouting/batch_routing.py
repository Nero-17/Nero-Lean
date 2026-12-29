"""Standalone writer-only candidate builder. No policy, ledger or queue mutation."""
from pathlib import Path
import sys,json,hashlib,os
import writer_api,task_packet,assembly_plan,dependency_graph
from review_api import need,digest,read

def frozen(out,file,sha):
    path=Path(file)
    need(path.is_absolute() and path.resolve()==path and path.is_relative_to(out),'untrusted frozen path')
    raw=path.read_bytes()
    need(hashlib.sha256(raw).hexdigest()==sha,'frozen input drift')
    return json.loads(raw)

def inputs(c,t,tasks,s,spec):
    o=Path(c['out'])
    pins=spec.pop('signed_inputs',{})
    index=spec.get('condition_index',{})
    need(set(pins)==set(t['deps'])=={v['id'] for v in index.values() if v.get('kind')!='external'},'dependency mismatch')
    need(not spec.get('events') and not spec.get('premises'),'untrusted replacement')
    events=[]
    for dep,p in pins.items():
        row=frozen(o,p['file'],p['sha256'])
        j=s['jobs'][dep]
        r=read(j['receipt'])
        need(row['id']==dep and row['version']==c['version'] and row['status']=='accepted'
             and row['reviewer_id']==c['manager_id'] and row['evidence']
             and row['receipt_sha256']==j['receipt_sha256']==digest(j['receipt'])
             and set(row['depends_on'])==set(tasks[dep]['deps'])
             and row['sha256']==j['sha256']==digest(j['source']),'signature drift')
        need(r['task']==dep and r['version']==c['version'] and r['module']==tasks[dep]['module']
             and r['ok'] is True and r['declaration_verified'] is True
             and r['actual_sha256']==row['sha256'] and r['frozen_types'][row['declaration']]==row['type'],
             'verification drift')
        events.append(row)
    return events

def run(c,p):
    w,o=writer_api.roots(c)
    need(writer_api.identity(c,p,'experiment_writer'),'writer only')
    tasks=writer_api.manifest(c)
    t=tasks[p['task']]
    k=t['id']
    need(t['lease']==p['lease'] and t.get('experimental') is True,'independent lease required')
    g=dependency_graph.load(w)
    need(writer_api.admitted(c,g),'admission closed')
    packet=task_packet.make(t)
    route=packet['route']
    need(packet['ready'],'route not ready')
    if route!='strict':
        return dict(route=route,action='manual' if route=='final' else 'native15',verified=False,promoted=False)
    need(t.get('route')=='strict','explicit strict route required')
    with writer_api.lock(o/'.queue15.lock'):
        s=writer_api.state(c)
        need(k not in s['jobs'] and writer_api.eligible(t,g,s),'stale or pending')
        spec=frozen(o,t['assembly_file'],t['assembly_sha256'])
        need(spec['id']==k and [spec['name']]==t['targets'] and spec['statement']==t['target'],'target mismatch')
        events=inputs(c,t,tasks,s,spec)
        candidate=assembly_plan.backfill(spec,events) if 'condition_index' in spec else assembly_plan.prepare(spec)
        need(not candidate['pending'] and candidate.get('ready',True) and candidate['source']
             and candidate.get('verified') is False,'pending assembly')
        raw=candidate['source'].encode()
        sha=hashlib.sha256(raw).hexdigest()
        base=o/'strict15'/k
        need(base.resolve()==base,'output alias')
        need(writer_api.manifest(c)==tasks and writer_api.admitted(c,g),'changed admission')
        base.mkdir(parents=True,exist_ok=True,mode=0o700)
        source=base/(sha+'.lean')
        if not source.exists():
            with source.open('xb') as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
        need(source.resolve()==source and digest(source)==sha,'candidate drift')
        request=dict(task=k,version=c['version'],module=t['module'],targets=t['targets'],lean_path=t['lean_path'],
            source=str(source),sha256=sha,project_root=str(o),out=str(base/('attempt-'+sha)),timeout=t.get('timeout',120))
        result=dict(task=k,route='strict',stage='awaiting_writer_approval',verified=False,promoted=False,
            manifest_sha256=c['manifest_sha256'],assembly_sha256=t['assembly_sha256'],request=request,
            inputs={e['id']:e['receipt_sha256'] for e in events})
        record=base/'handoff.json'
        if record.exists():
            need(not record.is_symlink() and read(record)==result,'handoff conflict')
        else: writer_api.save(record,result)
        return dict(result,candidate=candidate['source'],handoff=str(record))

def main(argv):
    try:
        need(len(argv)==2,'CONFIG INPUT.json')
        print(json.dumps(run(read(argv[0]),read(argv[1])),ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps(dict(error=str(e))),file=sys.stderr)
        return 2
if __name__=='__main__': sys.exit(main(sys.argv[1:]))
