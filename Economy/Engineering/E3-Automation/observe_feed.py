"""Read-only handoff from existing site manifests. No Lean or shell invocation."""
import csv, hashlib, json, re, time, os, uuid
from pathlib import Path

def scan(project, work):
    w = Path(work).resolve(strict=True)
    out = dict(project=project, observed=time.time(), pending=[], conflicts=[], failed=None, acceptance=False)
    if project == 'WAVE':
        def read(name):
            with (w/name).open(encoding='utf-8-sig', newline='') as f:
                return list(csv.DictReader(f,delimiter='\t'))
        seen = {}
        sent = set()
        for row in read('transfer-ready.tsv'):
            sent.add((row['file'],row['sha256'].lower()))
        for row in read('packages-ready.tsv'):
            n,h = row['file'],row['sha256'].lower()
            if not re.fullmatch(r'wave\d+\.tgz',n) or not re.fullmatch('[a-f0-9]{64}',h):
                raise ValueError('invalid package record')
            if n in seen and seen[n]!=h or any(a==n and b!=h for a,b in sent):
                out['conflicts'].append(n)
            seen[n]=h
        for n,h in seen.items():
            if (n,h) in sent or n in out['conflicts']:continue
            p=w/n
            if p.is_symlink() or not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=h:
                out['conflicts'].append(n)
            else:
                out['pending'].append(dict(name=n,sha256=h,age_s=int(time.time()-p.stat().st_mtime)))
        out['sent']=len(sent)
        out['stage']='check_conflict' if out['conflicts'] else 'transfer' if out['pending'] else 'inspect_remote_receipts'
    elif project=='QUEUE':
        q=w/'queue'
        if not q.is_dir():raise ValueError('missing site queue')
        reports=sorted(q.glob('check-*.json'),key=lambda p:p.stat().st_mtime)
        packs=sorted((p for p in q.glob('batch*.tgz') if re.fullmatch(r'batch[A-Z]\d+\.tgz',p.name)),key=lambda p:p.stat().st_mtime)
        if reports:
            r=json.loads(reports[-1].read_bytes())
            out['checked']={k:r.get(k) for k in ('batch','expected','ok','firstArtifact','reuse','joint','errors')}
            receipt=q/('batch'+reports[-1].stem[6:]+'logs')/'receipt'
            if receipt.is_file():
                out['failed']=sorted({a[0] for line in receipt.read_text().splitlines() if len(a:=line.split())==5 and a[2]=='False'})
                out['remaining']=sorted(set(r.get('missing',[]))-set(out['failed']))
        if packs:
            p=packs[-1]
            out['latest']=p.name
            if not p.with_suffix('.tsv').is_file():out['conflicts'].append(p.name)
            elif not list(q.glob(p.stem+'*logs/receipt')):
                out['pending'].append(dict(name=p.name,age_s=int(time.time()-p.stat().st_mtime)))
        current=out.get('checked',{}).get('batch') or ''
        checked=current and out.get('latest')=='batch'+current.split('r')[0]+'.tgz'
        out['stage']='inspect_manifest' if out['conflicts'] else 'reconcile_remote_before_send' if out['pending'] else 'check_receipt_chain' if not checked else 'repair_or_pack'
    else:raise ValueError(project)
    out['overdue']=[x['name'] for x in out['pending'] if x['age_s']>60]
    return out

def observe(project,work,seconds=0):
    root=Path(work)/'nero8-private'
    if not Path(work).is_dir() or root.is_symlink():raise ValueError('invalid work path')
    root.mkdir(mode=0o700,exist_ok=True)
    stop=time.monotonic()+seconds
    while not (root/'PAUSE').exists():
        try:data=scan(project,work)
        except Exception as e:data=dict(project=project,observed=time.time(),error=str(e),stage='inspect_site')
        tmp=root/uuid.uuid4().hex
        tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
        os.replace(tmp,root/'board.json')
        from repair_feed import write
        write(project,Path(work))
        print(json.dumps(data),flush=True)
        if time.monotonic()>=stop:break
        time.sleep(min(15,max(0,stop-time.monotonic())))

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('project',choices=['WAVE','QUEUE'])
    p.add_argument('work',type=Path)
    p.add_argument('--seconds',type=int,default=0)
    a=p.parse_args()
    observe(a.project,a.work,a.seconds)
