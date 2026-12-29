"""Read-only triage for LeanPilot timing receipts and an existing status table."""
import argparse, hashlib, json, re
from collections import defaultdict
from pathlib import Path
from wait_roots import profile

def identify(log):
    if log.endswith('EXIT 124\n'):
        return 'wall_timeout',124
    if log.endswith('EXIT 1\n'):
        if re.search(r'error[^\n]*(?:maximum number of heartbeats|deterministic\) timeout)',log):
            return 'heartbeats',1
        return 'other_failure',1
    return 'unconfirmed',None

def inspect(folder, timings, prefix):
    raw=(folder/'status.txt').read_bytes()
    status=raw.decode('utf-8-sig').splitlines()
    graph=profile(status)
    failures={p[0] for p in map(str.split,status) if p and p[1]=='FAIL'}
    groups=defaultdict(list)
    partial=0
    with timings.open('rb') as stream:
        for line in stream:
            if not line.endswith(b'\n'):
                partial+=1
                break
            t,n,h,base,cap,duration,rc=json.loads(line)
            if n in failures:
                groups[n,h].append([t,cap,duration,rc])
    records=[]
    for name,total,sole in graph['roots']:
        parts=name.split('.')
        if parts[0]!=prefix or len(parts)<2 or not all(re.fullmatch(r"[\w']+",p) for p in parts):
            raise ValueError('unexpected module path')
        mod=folder.joinpath(*parts[1:])
        entry=dict(module=name,waiting=total,sole=sole,kind='unconfirmed')
        try:
            key=mod.with_suffix('.failed')
            path=mod.with_suffix('.log')
            digest=key.read_text().strip()
            data=path.read_bytes()
            log=data.decode('utf-8',errors='replace').replace('\r\n','\n')
            kind,rc=identify(log)
            history=groups[name,digest]
            if (re.fullmatch('[a-f0-9]{64}',digest) and rc is not None and history
                and history[-1][-1]==rc and key.read_text().strip()==digest
                and path.read_bytes()==data):
                entry.update(key=digest,kind=kind,attempts=len(history),
                             last=history[-1],wall_timeouts=sum(a[-1]==124 for a in history))
        except FileNotFoundError:
            pass
        records.append(entry)
    if (folder/'status.txt').read_bytes()!=raw:
        raise ValueError('status changed, take a fresh sample')
    return dict(table_sha256=hashlib.sha256(raw).hexdigest(),counts=graph['counts'],
                incomplete_timing_lines=partial,unmapped=graph['unmapped'],
                shared=graph['shared'],failures=records)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('logs',type=Path)
    p.add_argument('timings',type=Path)
    p.add_argument('prefix')
    args=p.parse_args()
    print(json.dumps(inspect(args.logs,args.timings,args.prefix)))
