"""Prepare non-authoritative repair tickets for the existing site's sole dispatcher."""
import csv, hashlib, json, os, re, time, uuid, argparse
from pathlib import Path
from observe_feed import scan

def prepare(project,w):
    w=w.resolve(strict=True)
    tickets={}
    deferred={}
    def ticket(group,module,source,version,weight,reason):
        p=(w.parent/source).resolve()
        if w.parent not in p.parents or not p.is_file() or p.suffix!='.lean':
            deferred[module]='verify_source_location'
            return
        key=hashlib.sha256(p.read_bytes()).hexdigest()
        tickets[module]=dict(group=group,module=module,source=source,batch=version,impact=weight,
            observed_sha256=key,reason=reason[:240],id=project+'/'+module+'/'+key)
    if project=='WAVE':
        path=w/'rolling-errors.tsv'
        ctx=json.loads((w/'rolling-context.json').read_bytes())
        with path.open(encoding='utf-8-sig') as f:
            for r in csv.DictReader(f,delimiter='\t'):
                k=r['module']
                if not ctx.get(k,{}).get('matched') or str(ctx[k]['batch'])!=r['batch']:
                    deferred[k]='verify_updated_draft'
                    continue
                source=r['source']
                if not (w.parent/source).is_file():source='work/'+source
                ticket(Path(source).parent.name,k,source,r['batch'],int(r['descendants']),r['first_error'])
    elif project=='QUEUE':
        board=scan(project,w)
        version=board['checked']['batch']
        if not board.get('latest','').startswith('batch'+version.split('r')[0]+'.'):
            raise ValueError('reconcile newer batch before dispatch')
        if board['checked'].get('errors'):raise ValueError('inconsistent receipt chain')
        if not re.fullmatch(r'[A-Z]\d+(r\d+)?',version):raise ValueError('batch')
        path=w/'queue'/('batch'+version.split('r')[0]+'.tsv')
        with path.open(encoding='utf-8-sig') as f:
            rows={m:(s,h) for m,s,h in csv.reader(f,delimiter='\t')}
        for item in board['failed']:
            k=item.removesuffix('.lean').replace('/','.')
            if k not in rows:
                deferred[k]='verify_manifest'
                continue
            source,h=rows[k]
            ticket(Path(source).parent.name,k,source,version,None,'direct failure')
            if k in tickets and tickets[k]['observed_sha256']!=h:
                del tickets[k]
                deferred[k]='verify_updated_draft'
    else:raise ValueError(project)
    return dict(project=project,observed=time.time(),deferred=deferred,authority='proposal_only_recheck_lease_and_latest_revision',
        tickets=sorted(tickets.values(),key=lambda r:(-(r['impact'] or 0),r['group'],r['module'])))

def write(project,w):
    root=w/'nero8-private'
    if not root.is_dir() or root.is_symlink():raise ValueError('private board missing')
    try:data=prepare(project,w)
    except Exception as e:data=dict(project=project,observed=time.time(),error=str(e),tickets=[])
    temp=root/uuid.uuid4().hex
    temp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
    os.replace(temp,root/'repairs.json')
    print(project,len(data['tickets']),data.get('error'),[t['module'] for t in data['tickets'][:3]],flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('project',choices=['WAVE','QUEUE'])
    p.add_argument('work',type=Path)
    a=p.parse_args()
    write(a.project,a.work)
