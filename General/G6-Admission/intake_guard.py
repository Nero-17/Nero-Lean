"""Read-only preflight for a single publisher. Recheck under the publication lock."""
import json, re, sys, unicodedata
from pathlib import Path

def key(name):
    if not isinstance(name,str) or not name.endswith('.lean'):
        raise ValueError('expected relative .lean path')
    if any(not part or part in ('.','..') or part.rstrip(' .')!=part for part in name.split('/')) or any(c in name for c in (':','\\','\0')):
        raise ValueError('unsafe module path')
    return unicodedata.normalize('NFC',name).casefold()

def digest(value):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{64}',value):
        raise ValueError('require lowercase raw-byte SHA256')
    return value

def check(current,changes):
    if not isinstance(current,dict) or not isinstance(changes,list) or not changes:
        raise ValueError('expected current object and nonempty changes array')
    old={key(n):(n,digest(h)) for n,h in current.items()}
    if len(old)!=len(current): raise ValueError('ambiguous published names')
    seen=set()
    result=[]
    for change in changes:
        name=change['path']
        k=key(name)
        if k in seen: raise ValueError('duplicate candidate '+name)
        seen.add(k)
        h=digest(change['sha256'])
        if k in old:
            path,prior=old[k]
            if path!=name: raise ValueError('case or Unicode collision '+name)
            if h==prior: action='unchanged'
            elif change.get('base')!=prior: raise ValueError('name taken or stale base '+name)
            else: action='recheck_consumers'
        elif change.get('base') is not None: raise ValueError('missing base '+name)
        else: action='new'
        result.append([name,action])
    return result

def unique(pairs):
    obj=dict(pairs)
    if len(obj)!=len(pairs): raise ValueError('duplicate JSON key')
    return obj

if __name__=='__main__':
    if sys.argv[1]=='--test':
        name='A/B.lean'
        current={name:'a'*64}
        new=dict(path=name,sha256='b'*64)
        assert check({},[new])[0][1]=='new'
        assert check(current,[dict(new,base='a'*64)])[0][1]=='recheck_consumers'
        assert check(current,[dict(new,sha256='a'*64)])[0][1]=='unchanged'
        for batch in ([new],[dict(new,base='c'*64)],[dict(new,path='a/b.lean')],[dict(new,path='../B.lean')],[dict(new,path='Z.lean')]*2):
            try: check(current,batch)
            except ValueError: continue
            raise AssertionError(batch)
        print('OK')
    else:
        obj=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'),object_pairs_hook=unique)
        print(json.dumps(check(obj['current'],obj['changes'])))
