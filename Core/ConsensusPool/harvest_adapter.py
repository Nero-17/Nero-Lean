"""Offline candidate-only harvest. Python 3.11+. Use a dedicated target.
run(dict(upstream='/submissions', target='/candidate', task_ids=['t1'],
         verified_index='/verified-imports.json', verified_index_sha256='<64hex>'))
Inputs are a complete research/gaps.json snapshot (or records list) and
lean/Conjectures sources. No build, approval, network or Git operations.
"""
import difflib, fcntl, hashlib, importlib.util, json, re, sys, tempfile
from pathlib import Path

PIN = '2f97938ee529c19b8bf78daab1e9f32b0494e2b9'
def sha(data):
    return hashlib.sha256(data).hexdigest()

def _core():
    path = Path(__file__).resolve().parents[1]/'vendor/src/goldbach_harvest/core.py'
    code = path.read_bytes()
    if sha(code) != 'd3f9ae7778d47fc6571ae8cd08fc24272183ab9c23d795ac9e64fdb7fcdcb329':
        raise ValueError('harvest core pin mismatch')
    spec = importlib.util.spec_from_file_location('_nero_harvest_'+PIN, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    exec(compile(code, str(path), 'exec'), mod.__dict__)
    return mod

h = _core()

def safe(root, rel):
    p = root
    if Path(rel).is_absolute() or '..' in Path(rel).parts:
        raise ValueError('unsafe relative path')
    for piece in Path(rel).parts:
        p = p/piece
        if p.is_symlink():
            raise ValueError('symlink: '+rel)
    return p

class Local:
    def __init__(self, root):
        self.root = root
    def read(self, rel):
        data = safe(self.root, rel).read_bytes()
        cleaned = h.strip_lean_comments_and_strings(data.decode('utf8'))
        for line in cleaned.splitlines():
            if re.search(r'\bimport\b', line) and not re.fullmatch(
                    r"\s*(?:(?:public|private|meta)\s+)*import\s+[A-Za-z][A-Za-z0-9_.']*\s*", line):
                raise ValueError('unsupported import syntax in '+rel)
        return data

def _unique(items):
    d = {}
    for k,v in items:
        if k in d:
            raise ValueError('duplicate key '+k)
        d[k] = v
    return d

def _put(root, rel, data, result):
    p = safe(root, rel)
    old = p.read_bytes() if p.exists() else None
    if old == data:
        return
    result['diff'].append(''.join(difflib.unified_diff(
        (old or b'').decode().splitlines(True), data.decode().splitlines(True),
        'a/'+rel if old is not None else '/dev/null', 'b/'+rel)))
    p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
        f.write(data)
    Path(f.name).replace(p)

def _run(s, r):
    src = Path(s['upstream']).resolve(strict=True)
    dst = Path(s['target']).resolve()
    if src.is_relative_to(dst) or dst.is_relative_to(src):
        raise ValueError('target and upstream must be disjoint')
    raw = Path(s['verified_index']).read_bytes()
    if sha(raw) != s['verified_index_sha256']:
        raise ValueError('verified index SHA256 mismatch')
    entries = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(entries, dict) or any(not isinstance(v,str) or not re.fullmatch('[0-9a-f]{64}',v) for v in entries.values()):
        raise ValueError('invalid verified index')
    index = h.VerifiedIndex.from_json(raw.decode(), 'local')
    options = {}
    for k in ['task_ids','route_ids','task_id_prefixes','source_prefixes','source_contains']:
        vals = s.get(k,[])
        if not isinstance(vals,list) or not all(isinstance(v,str) and v.strip() for v in vals):
            raise ValueError(k)
        options[k] = tuple(vals)
    config = h.Config(**options, require_verified_index=True, aggregate_imports=True,
                      max_closure=int(s.get('max_closure',64)))
    if not config.has_selector:
        raise ValueError('selector required')
    records = {}
    if 'records' in s:
        for item in s['records']:
            rec = h.normalize_record(item)
            if not rec or rec['id'] in records:
                raise ValueError('invalid or duplicate record')
            records[rec['id']] = rec
    else:
        research = safe(src,'research')
        if any(p.is_symlink() for p in research.rglob('*')):
            raise ValueError('symlink in research')
        records = h.load_records(src)
    dst.mkdir(parents=True,exist_ok=True)
    with safe(dst,'.harvest_adapter.lock').open('a') as mutex:
        fcntl.flock(mutex,fcntl.LOCK_EX|fcntl.LOCK_NB)
        base = safe(dst,'Harvested')
        if base.exists() and any(p.is_symlink() for p in base.rglob('*')):
            raise ValueError('symlink in candidate')
        locks = h.load_lock_store(base/'harvest-lock.json').tasks
        ag = safe(dst,'Harvested.lean')
        if ag.exists() and not ag.read_text().startswith(h.AGGREGATE_MARKER+'\n'):
            raise ValueError('aggregate conflict')
        wanted = {i for i,x in records.items() if h.record_matches(x,config)}
        keys = wanted | set(locks) | set(config.task_ids)
        revoked = set()
        for i in keys | set(records):
            x = records.get(i,{})
            ref = x.get('refutation')
            if not x or str(x.get('status','')).lower() in ('refuted','withdrawn','retracted','revoked') or (
                    isinstance(ref,dict) and ref.get('status') not in ('withdrawn','rejected')):
                revoked.update([x.get('module'), locks.get(i,{}).get('module')])
                if i in keys:
                    r['alerts'].append(i)
        modules = set()
        existing = {str(p.relative_to(dst)).casefold():str(p.relative_to(dst)) for p in base.rglob('*')}
        for i in sorted(keys):
            if i in r['alerts']:
                continue
            try:
                if not h.TASK_ID_RE.fullmatch(i):
                    raise ValueError('invalid task id')
                x = records[i]
                module,_ = h.resolve_record_file(x)
                files,shim,_,_ = h.resolve_closure(Local(src),module,'Harvested',config,index)
                if shim:
                    raise ValueError('external shim requires review')
                if any(f.module in revoked for f in files):
                    r['alerts'].append(i)
                    continue
                bymod = {f.module:f for f in files}
                def visit(m,stack):
                    if m in stack:
                        raise ValueError('dependency cycle')
                    if m in bymod and m not in done:
                        for dep in bymod[m].imports:
                            visit(dep,stack|{m})
                        done.add(m)
                done = set()
                visit(module,set())
                hashes = {f.target_rel.removeprefix('Harvested/'):f.sha256 for f in files}
                lockrel = 'Harvested/.locks/'+i+'.json'
                paths = [f.target_rel for f in files]+[lockrel]
                if h.find_case_collisions(paths) or any(existing.get(p.casefold(),p)!=p for p in paths):
                    raise ValueError('case conflict')
                for f in files:
                    p = safe(dst,f.target_rel)
                    if p.exists() and sha(p.read_bytes())!=f.sha256:
                        raise ValueError('content conflict '+f.module)
                if i in locks:
                    if locks[i].get('module')!=module or locks[i].get('files')!=hashes or any(
                            not safe(dst,f.target_rel).is_file() for f in files):
                        raise ValueError('locked closure changed')
                    r['locked'].append(i)
                else:
                    with tempfile.TemporaryDirectory(dir=dst) as tmp:
                        lock = h.write_task_lock(Path(tmp), i, dict(module=module, files=hashes,
                            source=x.get('source'),verified_index_sha256=sha(raw),harvest_pin=PIN))
                        for f in files:
                            _put(dst,f.target_rel,f.data,r)
                        _put(dst,lockrel,lock.read_bytes(),r)
                    r['ready'].append(i)
                    existing.update({p.casefold():p for p in paths})
                modules.add(module)
            except (OSError,ValueError,h.HarvestError) as exc:
                r['conflicts'][i] = str(exc)
        r['aggregate'] = h.AGGREGATE_MARKER+'\n'+''.join('import '+m+'\n' for m in sorted(modules))
        _put(dst,'Harvested.lean',r['aggregate'].encode(),r)
        r['ok'] = bool(modules) and not r['conflicts'] and not r['alerts']

def run(spec:dict)->dict:
    result = dict(ok=False,ready=[],locked=[],conflicts={},alerts=[],diff=[],aggregate='',
                  candidate_only=True,published=False,harvest_pin=PIN)
    try:
        _run(spec,result)
    except (ValueError,KeyError,TypeError,OSError,h.HarvestError) as exc:
        result['error'] = str(exc)
    return result
