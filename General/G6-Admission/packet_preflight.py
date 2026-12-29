"""Offline release check: python3 -B packet_preflight.py MANIFEST SHA256.

Use the digest from an independent frozen approval. Reads one regular manifest
and calls only pure packet builders. Exit 0 means no lexical finding, 1 means
missing material or manual review, 2 means invalid input. Never authorizes work.
Lexical matching cannot resolve shadowing, elaboration, imported definitions,
macros, inferred instances or notation. Review ambiguous findings independently.
"""
import hashlib
import json
import os
import re
import stat
import sys
import task_packet
import packed_context

_NAME=r"[^\W\d][\w']*(?:\.[^\W\d][\w']*)*"
_HEAD=r"(?m)^[ \t]*(?:@\[[^\]\n]*\]\s*)*(?:(?:private|protected|noncomputable|unsafe|partial|local|scoped)\s+)*"
_DECL=re.compile(_HEAD+r"(def|abbrev|structure|class|inductive|opaque|instance)\s+("+_NAME+r")")
_CMD=re.compile(_HEAD+r"(?:def|abbrev|structure|class|inductive|opaque|instance|theorem|lemma|example|variable|open|end|section|namespace|attribute|set_option|import|universe|notation|macro|syntax|mutual|axiom)\b")
_AMBIG=re.compile(r'(?:«|»|\b(?:syntax|macro|notation|instance|mutual|elab|infix|alias|export|deriving|where\s+instance)\b)')
_ID=re.compile(r'[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,199}')


def _tokens(text):
    return set(re.findall(r"[\w']+",text))


def _strip(text):
    return re.sub(r'--[^\n]*|/-[\s\S]*?-/|"(?:\\.|[^"\\])*"', ' ',text)


def _definitions(text):
    defs={}
    uncertain=bool(_AMBIG.search(text) or '/-' in text or '"' in text)
    clean=_strip(text)
    starts=list(_CMD.finditer(clean))
    for i,m in enumerate(starts):
        decl=_DECL.match(clean,m.start())
        if not decl:
            continue
        name=decl[2].split('.')[-1]
        body=clean[m.start():starts[i+1].start() if i+1<len(starts) else len(clean)].strip()
        if name in defs or len(name)>128 or decl[1]=='instance':
            uncertain=True
        defs[name]=body
    if len(task_packet._LOCAL_DECL.findall(clean))!=len(defs):
        uncertain=True
    return defs,uncertain


def check_task(task):
    uid=task['id']
    prefix=task['prefix']
    target=task['target']
    defs,uncertain=_definitions(prefix)
    issues=set()
    if uncertain or target.strip() not in prefix:
        issues.add('manual_scope')
    if task.get('prefix_sha256',hashlib.sha256(prefix.encode()).hexdigest())!=hashlib.sha256(prefix.encode()).hexdigest():
        issues.add('prefix_drift')
    needed=set()
    active=list(_tokens(_strip(target)) & defs.keys())
    while active:
        key=active.pop()
        if key in needed:
            continue
        needed.add(key)
        active.extend((_tokens(defs[key]) & defs.keys())-needed)
    row={}
    try:
        r=task_packet.make(task)
        if not r['model_required']:
            return dict(id=uid,status='non_model')
        if not r['ready']:
            issues.add('packet_blocked')
        else:
            # Model fields only. No actor, lease, provenance or unapproved extras.
            clean={k:r['packet'][k] for k in task_packet._FIELDS if k in r['packet']}
            sent=packed_context.unpack(packed_context.pack([clean]))
            if sent!=[clean]:
                issues.add('packet_filtered')
            else:
                row=sent[0]
    except (TypeError,ValueError,KeyError):
        issues.add('packet_invalid')
    if row.get('target')!=target:
        issues.add('target_filtered')
    if any(s not in row.get('context',[]) for s in task.get('required_context',[])):
        issues.add('required_context_filtered')
    visible={}
    for part in [row.get('target',''),*row.get('context',[])]:
        pieces,ambiguous=_definitions(part)
        if ambiguous or visible.keys() & pieces.keys():
            issues.add('manual_context')
        visible.update(pieces)
    missing=sorted(needed-visible.keys())
    for name in needed & visible.keys():
        if defs[name].split()!=visible[name].split():
            issues.add('manual_definition')
    if missing:
        issues.add('missing_definition')
    return dict(id=uid,status='missing' if missing else 'review' if issues else 'clear',
                missing=missing,issues=sorted(issues))


def _unique(pairs):
    d=dict(pairs)
    if len(d)!=len(pairs):
        raise ValueError()
    return d


def inspect(path,sha256):
    if not re.fullmatch('[a-f0-9]{64}',sha256):
        raise ValueError()
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError()
        data=f.read(67108865)
    if len(data)>67108864 or hashlib.sha256(data).hexdigest()!=sha256:
        raise ValueError()
    rows=json.loads(data,object_pairs_hook=_unique)['tasks']
    if not isinstance(rows,list) or not rows or len({r['id'] for r in rows})!=len(rows):
        raise ValueError()
    results=[]
    for task in rows:
        if not _ID.fullmatch(task['id']):
            raise ValueError()
        try:
            results.append(check_task(task))
        except Exception:
            results.append(dict(id=task['id'],status='review',issues=['malformed_task']))
    return results


def main(args):
    try:
        if len(args)!=2:
            raise ValueError()
        rows=inspect(*args)
        print(json.dumps(dict(scope='lexical_only',items=rows),ensure_ascii=False))
        return int(any(r['status'] in ('missing','review') for r in rows))
    except Exception:
        print('{"status":"invalid_manifest"}')
        return 2


if __name__=='__main__':
    sys.exit(main(sys.argv[1:]))
