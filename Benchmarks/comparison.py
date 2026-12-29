"""Offline v15.1 accounting. One JSON array of attempts. A batch is one unit.
Fields: unit, arm A-D, cache cold/warm, frozen_sha256, resources, acceptance,
receipt (unique SHA256), attempt (1-based), start/end (epoch seconds), success.
Optional usage is the COMPLETE list of exclusive native session counter windows
{session,unit,exclusive:true,start,end,before,after}. Never apportion batch data.
Use unique unit per repetition. Inputs are attestations, not proof verification.
"""
import json, math, re, sys
from collections import defaultdict
from statistics import median

def stats(values):
    v = sorted(x for x in values if x is not None)
    return dict(n=len(v), median=median(v) if v else None,
                p90=v[math.ceil(.9*len(v))-1] if v else None)

def ordered(x,y):
    return all(type(t) in (int,float) and math.isfinite(t) for t in (x,y)) and 0 <= x < y

def string(v):
    return isinstance(v,str) and bool(v.strip())

def report(rows):
    groups, windows, receipts = defaultdict(list), defaultdict(list), set()
    invalid, issues, amounts = set(), [], {}
    if not isinstance(rows,list):
        raise ValueError("JSON array required")
    for i,r in enumerate(rows):
        key = r['cache'],r['unit'],r['arm']
        if (key[0] not in ('cold','warm') or not string(key[1]) or key[2] not in tuple('ABCD')
            or not all(re.fullmatch('[a-f0-9]{64}',r[k]) for k in ('receipt','frozen_sha256'))
            or not r['resources'] or not string(r['acceptance']) or r['receipt'] in receipts
            or type(r['attempt']) is not int or r['attempt'] < 1 or type(r['success']) is not bool
            or not ordered(r['start'],r['end'])):
            raise ValueError('invalid attempt or duplicate receipt at row '+str(i))
        receipts.add(r['receipt'])
        groups[key].append(i)
        amounts[i] = 0
        if not r.get('usage'):
            invalid.add(i)
        for w in r.get('usage') or []:
            if not string(w['session']) or not ordered(w['start'],w['end']):
                raise ValueError('unidentifiable session window')
            windows[w['session']].append((w['start'],w['end'],i,w))
            if (w.get('exclusive') is not True or w.get('unit') != key[1]
                or w['start'] < r['start'] or w['end'] > r['end']
                or any(type(w.get(k)) is not int for k in ('before','after'))
                or not 0 <= w['before'] <= w['after']):
                invalid.add(i)
            else:
                amounts[i] += w['after']-w['before']
    for seq in windows.values():
        seq.sort(key=lambda t:t[0])
        last = None
        for start,end,i,w in seq:
            if last:
                _,prev,j,p = last
                if start < prev or (i not in invalid and j not in invalid and w['before'] < p['after']):
                    invalid.update((i,j))
                if end <= prev:
                    continue
            last = start,end,i,w
    summary, matches = [], {}
    for cache,unit in sorted({k[:2] for k in groups}):
        runs, signatures = {},set()
        for arm in 'ABCD':
            ids = sorted(groups.get((cache,unit,arm),()),key=lambda i:rows[i]['attempt'])
            if not ids:
                continue
            first,final = rows[ids[0]],rows[ids[-1]]
            for n,i in enumerate(ids):
                r = rows[i]
                signatures.add((r['frozen_sha256'],json.dumps(r['resources'],sort_keys=True),r['acceptance']))
                if r['attempt'] != n+1 or n and (rows[ids[n-1]]['success'] or rows[ids[n-1]]['end'] > r['start']):
                    raise ValueError('broken retry sequence at row '+str(i))
            runs[arm] = dict(success=final['success'], failures=len(ids)-int(final['success']),
                retries=len(ids)-1, wall_s=final['end']-first['start'],
                execution_s=sum(rows[i]['end']-rows[i]['start'] for i in ids),
                tokens=None if invalid.intersection(ids) else sum(amounts[i] for i in ids))
        reasons = []
        if len(runs)!=4: reasons.append('missing arms '+''.join(a for a in 'ABCD' if a not in runs))
        if len(signatures)!=1: reasons.append('freeze/resource/acceptance mismatch')
        if not all(r['success'] for r in runs.values()): reasons.append('failed')
        if not reasons: matches[cache,unit]=runs
        summary.append(dict(cache=cache,unit=unit,runs=runs,excluded=reasons))
    metrics = {}
    for cache in ('cold','warm'):
        matched = [r for (c,u),r in matches.items() if c==cache]
        metrics[cache] = dict(observed=sum(s['cache']==cache for s in summary),matched=len(matched),
            token_complete=sum(all(t['tokens'] is not None for t in runs.values()) for runs in matched),
            D_vs_baseline_pct={a:{k:stats([100*(r['D'][k]/r[a][k]-1) for r in matched
                if r[a][k] and r['D'][k] is not None]) for k in ('wall_s','execution_s','tokens')} for a in 'ABC'})
    return dict(version='15.1',attempts=len(rows),token_measured=len(rows)-len(invalid),
                token_unknown_rows=sorted(invalid),metrics=metrics,units=summary)

if __name__=='__main__':
    with open(sys.argv[1]) as f:
        print(json.dumps(report(json.load(f)),allow_nan=False,indent=2))
