"""Pure packet codec. The caller supplies trusted worker identity and authenticated ack."""
import hashlib
import json
import re
import unicodedata

_LISTS=('context','predecessors','hints')
_KEYS=('id','target','first_error','retry_of')+_LISTS
_ID=re.compile(r'[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,199}')
_HEX=re.compile('[0-9a-f]{64}')
_PRIVATE=re.compile(r'(?i)(?:-----BEGIN .*PRIVATE KEY|\b(?:password|api[_-]?key|authorization|bearer|access[_-]?token|lease|lease[_-]?token|actor_id)\s*[:= ]|https?://|[a-z]:[\\/]|\\\\|(?:^|[\s"\'(=])(?:~|\.\.)?/[^\s/]+/|/(?:home|mnt|tmp|root|var|Users|etc|opt|srv|run|private)/)')


def _check(ok):
    if not ok:
        raise ValueError('invalid packet or acknowledgment')


def _text(s):
    _check(isinstance(s,str) and s.strip() and len(s)<=1048576 and not _PRIVATE.search(s))
    _check(not any(c!='\n' and unicodedata.category(c)[0]=='C' for c in s))
    return s


def _lines(lines):
    _check(isinstance(lines,list) and len(lines)<=65536)
    return [_text(v) for v in lines]


def _bytes(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')


def context_digest(lines):
    return hashlib.sha256(_bytes(list(dict.fromkeys(_lines(lines))))).hexdigest()


def _base(known):
    if not isinstance(known,dict):
        return [],None
    ack=known.get('ack')
    if not isinstance(ack,dict):
        return [],None
    for k in ('actor_id','version'):
        if not isinstance(known.get(k),str) or not known[k].strip() or known[k]!=ack.get(k):
            return [],None
    try:
        lines=_lines(ack.get('context'))
        if lines and len(set(lines))==len(lines) and context_digest(lines)==ack.get('sha256'):
            return lines,ack['sha256']
    except ValueError:
        pass
    return [],None


def _row(row):
    _check(isinstance(row,dict) and _ID.fullmatch(_text(row.get('id'))))
    _text(row.get('target'))
    if 'retry_of' in row:
        _check(_HEX.fullmatch(_text(row['retry_of'])))
    if 'first_error' in row:
        _check(len(_text(row['first_error']))<=320)
    return {k:(_lines(row[k]) if k in _LISTS else row[k]) for k in _KEYS if k in row}


def _encode(rows,base,digest,deferred,rejected):
    pool=[]
    table={}
    prior={s:-i-1 for i,s in enumerate(base)}
    used=False
    items=[]
    for row in rows:
        item={k:v for k,v in row.items() if k not in _LISTS}
        for k in _LISTS:
            if k not in row:
                continue
            refs=[]
            for text in row[k]:
                if k=='context' and text in prior:
                    used=True
                    refs.append(prior[text])
                else:
                    if text not in table:
                        table[text]=len(pool)
                        pool.append(text)
                    refs.append(table[text])
            item[k]=refs
        items.append(item)
    out=dict(items=items,pool=pool,deferred=deferred,rejected=rejected)
    if used:
        out['base']=digest
    return out


def pack(rows,max_bytes=16384,known=None):
    """Budget applies to the entire compact UTF-8 JSON reply, including status IDs."""
    _check(type(max_bytes) is int and max_bytes>0 and isinstance(rows,list) and len(rows)<=64)
    rows=[_row(r) for r in rows]
    ids=[r['id'] for r in rows]
    _check(len(set(ids))==len(ids))
    base,digest=_base(known)
    kept=[]
    rejected=[]
    for row in rows:
        one=_encode([row],base,digest,[],[])
        if len(_bytes(one))>max_bytes:
            rejected.append(row['id'])
        else:
            kept.append(row)
    for n in range(len(kept)+1):
        trial=_encode(kept[:n],base,digest,[r['id'] for r in kept[n:]],rejected)
        if len(_bytes(trial))>max_bytes:
            if n<=1:
                raise ValueError('budget cannot fit task and status IDs')
            break
        result=trial
    return result


def unpack(bundle,known=None):
    """Restore selected rows. Reject stale acks, malformed or noncanonical references."""
    _check(isinstance(bundle,dict) and set(bundle)<= {'items','pool','base','deferred','rejected'})
    _check({'items','pool','deferred','rejected'}<=set(bundle))
    pool=_lines(bundle['pool'])
    base,digest=_base(known) if 'base' in bundle else ([],None)
    if 'base' in bundle:
        _check(digest and digest==bundle['base'])
    rows=[]
    _check(isinstance(bundle['items'],list) and len(bundle['items'])<=64)
    for item in bundle['items']:
        _check(isinstance(item,dict) and set(item)<=set(_KEYS))
        row=dict(item)
        for k in _LISTS:
            if k not in row:
                continue
            refs=row[k]
            _check(isinstance(refs,list) and len(refs)<=65536)
            row[k]=[]
            for i in refs:
                _check(type(i) is int and (0<=i<len(pool) or (k=='context' and -len(base)<=i<0)))
                row[k].append(pool[i] if i>=0 else base[-i-1])
        rows.append(_row(row))
    ids=[r['id'] for r in rows]+_lines(bundle['deferred'])+_lines(bundle['rejected'])
    _check(len(ids)<=64 and len(ids)==len(set(ids)) and all(_ID.fullmatch(k) for k in ids))
    _check(bundle==_encode(rows,base,digest,bundle['deferred'],bundle['rejected']))
    return rows
