from collections import Counter, defaultdict
import sys, pathlib, json, hashlib
def profile(lines):
    states, edges = {}, defaultdict(set)
    for line in lines:
        parts=line.strip().split(maxsplit=2)
        if not parts: continue
        if len(parts)<2 or parts[1] not in ('PASS','FAIL','WAIT'): raise ValueError('invalid status')
        name, status=parts[:2]
        if name in states: raise ValueError('duplicate module '+name)
        states[name]=status
        if status=='WAIT' and len(parts)==3:
            for parent in parts[2].replace(',',' ').split(): edges[parent].add(name)
    affected={}
    for root in sorted(k for k in states if states[k]=='FAIL'):
        seen=set()
        todo=[root]
        while todo:
            for child in edges.get(todo.pop(),()):
                if child not in seen:
                    seen.add(child)
                    todo.append(child)
        affected[root]=seen
    hits=Counter(x for group in affected.values() for x in group)
    groups=Counter()
    for child in hits:
        groups[tuple(k for k,v in affected.items() if child in v)]+=1
    return dict(counts=dict(Counter(states.values())),groups=groups.most_common(),roots=sorted([(k,len(v),sum(hits[x]==1 for x in v)) for k,v in affected.items()], key=lambda r:(-r[2],-r[1],r[0])),unmapped=sorted(k for k,s in states.items() if s=='WAIT' and k not in hits),missing=sorted(set(edges)-set(states)),shared=sum(n>1 for n in hits.values()))
if __name__=='__main__':
    if sys.argv[1]=='--test':
        r=profile(['a FAIL','b FAIL','c WAIT a,b','d WAIT c','e WAIT a','f WAIT z','g WAIT g','h PASS'])
        assert r['roots']==[('a',3,1),('b',2,0)] and r['shared']==2 and r['unmapped']==['f','g'] and r['missing']==['z']
        assert profile(['a PASS'])['roots']==[]
        assert r['groups']==[(('a','b'),2),(('a',),1)]
        try:profile(['a FAIL','a PASS'])
        except ValueError:pass
        else:raise AssertionError()
        print('OK')
    else:
        data=pathlib.Path(sys.argv[1]).read_bytes()
        print(json.dumps(dict(sha256=hashlib.sha256(data).hexdigest(),**profile(data.decode('utf-8-sig').splitlines()))))
