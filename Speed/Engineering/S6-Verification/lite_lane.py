"""V6-style bounded pipeline lanes for NeroLean Lite.

Each lane has its own isolated output/configuration. A lane runs the existing
strict V15.1 writer once, while independent lanes run concurrently. No lane
signs, promotes, or changes the formal acceptance rules.
"""
import json,os,re,sys,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import writer_api

_NAME=re.compile(r"[A-Za-z0-9_-]{1,80}")

def _read(path):
    p=Path(path)
    if not p.is_absolute() or p.resolve()!=p:
        raise ValueError("absolute plan required")
    with p.open(encoding="utf-8") as f: return json.load(f)

def _save(path,obj):
    p=Path(path); tmp=p.with_name('.lite-tmp-'+str(os.getpid()))
    with tmp.open('x',encoding='utf-8') as f:
        json.dump(obj,f,ensure_ascii=False); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,p)

def _plan(raw):
    root=Path(raw['root'])
    if not root.is_absolute() or root.resolve()!=root or not root.is_dir(): raise ValueError('invalid private root')
    lanes=raw['lanes']
    if not isinstance(lanes,list) or not 1<=len(lanes)<=64: raise ValueError('invalid lanes')
    seen=set(); outs=[]
    for lane in lanes:
        name=lane['id']; cfg=Path(lane['config'])
        if not _NAME.fullmatch(name) or name in seen: raise ValueError('duplicate lane')
        if not cfg.is_absolute() or cfg.resolve()!=cfg: raise ValueError('invalid config')
        c=_read(cfg)
        out=Path(c['out'])
        if not out.is_absolute() or out.resolve()!=out or not out.is_dir(): raise ValueError('invalid output')
        if any(out==x or out.is_relative_to(x) or x.is_relative_to(out) for x in outs): raise ValueError('overlapping outputs')
        if c.get('experiment_writer')!=raw['writer'] or c.get('experiment_writer_id')!=raw['writer_id']:
            raise ValueError('writer mismatch')
        seen.add(name); outs.append(out)
    return root,lanes

def _invoke(root,lane,action,writer,writer_id):
    cfg=Path(lane['config']); c=_read(cfg); out=Path(c['out'])
    if (root/'.lite-stop').exists() or (out/'.lite-stop').exists(): return {'stopped':True}
    # writer_api's own service lock and admission checks remain authoritative.
    result=writer_api.run(c,'once',dict(actor=writer,actor_id=writer_id),str(cfg))
    return result

def run(plan_path,action):
    raw=_read(plan_path); root,lanes=_plan(raw)
    stop=root/'.lite-stop'
    if action=='status':
        return {'stopped':stop.exists(),'lanes':[x['id'] for x in lanes], 'mode':'bounded_pipeline'}
    if action=='stop':
        _save(stop,{'ts':time.time(),'reason':'manager_stop'}); return {'stopped':True}
    if action not in ('once','drain'): raise ValueError('action')
    def one(lane):
        rows=[]
        while True:
            r=_invoke(root,lane,action,raw['writer'],raw['writer_id']); rows.append(r)
            if action=='once' or r.get('idle') or r.get('stopped') or r.get('stage') not in ('pass','math'): break
        return lane['id'],rows
    with ThreadPoolExecutor(max_workers=len(lanes)) as pool:
        data=dict(pool.map(one,lanes))
    return {'lanes':data,'promoted':False,'mode':'bounded_pipeline'}

def main(argv):
    try:
        if len(argv)!=2: raise ValueError('PLAN ACTION')
        print(json.dumps(run(argv[0],argv[1]),ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps({'error':str(e)},ensure_ascii=False),file=sys.stderr); return 2

if __name__=='__main__': raise SystemExit(main(sys.argv[1:]))
