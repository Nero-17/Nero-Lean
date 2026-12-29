"""Read-only audit of incremental replay receipts, never final acceptance."""
import argparse
from pathlib import Path
import hashlib
import json
import re


def require(ok, message):
    if not ok:
        raise ValueError(message)


def lines(path):
    return path.read_text(encoding='utf-8').splitlines()


def index(batch):
    names = lines(batch/'list')
    require(names and len(set(names))==len(names), 'empty or duplicate module list')
    require(all(re.fullmatch(r"[A-Za-z_][A-Za-z_0-9']*", n) for n in names),
            'unsupported module naming')
    manifest = {}
    for line in lines(batch/'manifest'):
        digest, name = line.split('  ', 1)
        require(name not in manifest and re.fullmatch('[0-9a-f]{64}',digest), 'bad manifest')
        manifest[name]=digest
    require(len(manifest)==2*len(names), 'manifest length')
    pairs = {n:(manifest[n+'.lean'],manifest['.lake/build/lib/lean/'+n+'.olean']) for n in names}
    src = 'JointImport'+batch.name[5:]
    if not (batch/(src+'.lean')).exists():
        src='Together'
    srcpath=batch/(src+'.lean')
    require(lines(srcpath)==['import '+n for n in names], 'import list differs')
    report=json.loads((batch/'out/report.json').read_bytes())
    digest=hashlib.sha256(srcpath.read_bytes()).hexdigest()
    main=[x for x in report['attempts'] if x.get('module')==src and x.get('tag')=='main']
    require(len(main)==1 and main[0].get('source')==digest and main[0].get('ok') is True
            and main[0].get('rc')==0 and report.get('probe_ok') is True, 'import receipt')
    extra=lines(batch/'extra')
    verified=lines(batch/'verified')
    require(len(set(verified))==len(verified)==len(extra) and set(extra)==set(verified)
            and set(verified)<=set(names), 'replay list differs')
    for n in verified:
        require(lines(batch/(n+'.exit'))==['0'] and 'replaying '+n in lines(batch/(n+'.check')),
                'incomplete replay '+n)
    config=json.loads((batch/'run.json').read_bytes())
    rev=config.get('revision')
    require(isinstance(rev,str) and rev.strip(), 'missing revision')
    return pairs,verified,rev


def check_snapshot(root, pairs):
    checked = {}
    for name, expected in pairs.items():
        for path, digest in zip((root/(name+'.lean'),
                                 root/'.lake/build/lib/lean'/(name+'.olean')), expected):
            before = path.stat()
            with path.open('rb') as f:
                h = hashlib.sha256()
                for block in iter(lambda: f.read(1024*1024), b''):
                    h.update(block)
            require(h.hexdigest()==digest, 'snapshot digest mismatch '+str(path))
            checked[path] = before
    for path, stamp in checked.items():
        latest = path.stat()
        require(all(getattr(latest,k)==getattr(stamp,k) for k in
                    ('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns')),
                'snapshot changed during audit '+str(path))
    return len(checked)


def audit(folder, target, snapshot=None):
    batches=sorted((p for p in folder.glob('Joint*') if re.fullmatch('Joint[0-9]+',p.name)
                    and p.is_dir() and int(p.name[5:])<=target),key=lambda p:int(p.name[5:]))
    require(batches and batches[-1].name=='Joint'+str(target), 'target absent')
    current,delta,rev=index(batches[-1])
    seen=set()
    kept=[]
    skip={}
    for batch in batches:
        try:
            pairs,verified,version=index(batch)
            require(rev==version,'revision mismatch')
            seen.update((n,pairs[n]) for n in verified)
            kept.append(batch.name)
        except (OSError,ValueError,KeyError,TypeError) as err:
            if batch==batches[-1]:
                raise
            skip[batch.name]=str(err)[:140]
    checked=check_snapshot(snapshot,current) if snapshot is not None else None
    require(index(batches[-1])==(current,delta,rev),'target changed during audit')
    missing=[n for n,key in current.items() if (n,key) not in seen]
    return dict(snapshot_files_checked=checked,target=target,revision=rev,imports=len(current),increment=len(delta),
                batches=len(kept),excluded=skip,matching_pairs=len(current)-len(missing),
                missing_replay_pairs=missing,full_acceptance_required=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('folder',type=Path)
    cli.add_argument('target',type=int)
    cli.add_argument('--snapshot',type=Path,help='immutable project snapshot on the verifier')
    args=cli.parse_args()
    print(json.dumps(audit(args.folder,args.target,args.snapshot)))
