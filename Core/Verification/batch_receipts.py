"""Read one local batch. Only observed compiler runs count, never reuse or blocked rows."""
import csv
import gzip
import zlib
import io
from pathlib import Path, PureWindowsPath
import re
import tarfile
from collections import Counter

_DIGEST = re.compile('[0-9a-f]{64}')
_MODULE = re.compile(r"[\w'‌.]+")
_LIMIT = 64 << 20


def _safe(root, name):
    path = PureWindowsPath(name)
    if path.anchor or '..' in path.parts or ':' in name:
        raise ValueError('unsafe path')
    result = root.joinpath(*path.parts).resolve()
    if not result.is_relative_to(root):
        raise ValueError('link outside work')
    return result


def _read(path):
    with path.open('rb') as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError('oversize input')
    return data


def _lines(data):
    if not data.endswith(b'\n'):
        raise ValueError('incomplete record')
    return data.decode('utf-8-sig').splitlines()


def _manifest(data, first):
    rows = csv.reader(_lines(data), delimiter='\t', strict=True)
    if first and next(rows, [])[:3] != ['module','sha256','source']:
        raise ValueError('unexpected header')
    out = {}
    for row in rows:
        if len(row) < 3:
            raise ValueError('short row')
        key, src, digest = (row[0],row[2],row[1]) if first else row[:3]
        if key in out or not _DIGEST.fullmatch(digest):
            raise ValueError('ambiguous manifest')
        out[key] = (src,digest)
    return out


def _archive(path, batch):
    raw = _read(path)
    if raw.startswith(b'\x1f\x8b'):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(_LIMIT + 1)
    if len(raw)>_LIMIT or len(raw)%512 or not raw.endswith(bytes(1024)):
        raise ValueError('incomplete tar')
    logs = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as archive:
        for entry in archive:
            if entry.name == 'results'+batch or entry.name.startswith('out'+batch+'/'):
                if entry.isdir():
                    continue
                if not entry.isfile() or entry.name in logs or entry.size>_LIMIT:
                    raise ValueError('ambiguous archive')
                logs[entry.name] = archive.extractfile(entry).read()
    return logs


def collect(work: Path, project: str, batch: str) -> list[dict]:
    """Return historical results for frozen sources. Callers must rehash live edits."""
    batch = str(batch)
    first = project.upper() == 'WAVE'
    if not (first or project.upper() == 'QUEUE') or not re.fullmatch(
            r'[0-9]+' if first else r'batchNativeReady[0-9]+', batch):
        return []
    try:
        return _collect(work.resolve(), first, batch)
    except (OSError, ValueError, EOFError, zlib.error, tarfile.TarError, csv.Error, RuntimeError, KeyError):
        return []


def _wave(work,batch):
    rows = _manifest(_read(_safe(work,'wave'+batch+'.tsv')),True)
    extra = _safe(work,'wave'+batch+'-recheck.tsv')
    if extra.exists():
        for key,value in _manifest(_read(extra),True).items():
            if rows.setdefault(key,value) != value:
                raise ValueError('conflicting recheck')
    return rows


def _prior(work,batch,lines,rows):
    # First occurrence in reverse order wins even on a digest mismatch.
    # Never jump across a missing, truncated or conflicting generation.
    missing = {f[0] for line in lines if len(f:=line.split())==6
               and f[2] in ('True','False') and _MODULE.fullmatch(f[0])} - rows.keys()
    origins = {}
    for n in range(int(batch)-1,0,-1):
        if not missing:
            break
        try:
            previous = _wave(work,str(n))
        except (OSError,ValueError,csv.Error,RuntimeError,KeyError):
            break
        for key in missing.intersection(previous):
            rows[key] = previous[key]
            origins[key] = str(n)
            missing.remove(key)
    return origins


def _collect(work, first, batch):
    subset = None
    artifacts = {}
    if first:
        rows = _wave(work,batch)
        file = _safe(work,'status'+batch+'logs.tgz.read')
        logs = _archive(file,batch)
        lines = _lines(logs['results'+batch])
        origins = _prior(work,batch,lines,rows)
        ref = str(file)+'!results'+batch
        def log(key):
            return logs.get(f'out{batch}/{key}.log',b'')
    else:
        base = 'queue/'+batch+'logs/'
        rows = _manifest(_read(_safe(work,'queue/'+batch+'.tsv')),False)
        if rows != _manifest(_read(_safe(work,base+'frozen.tsv')),False):
            return []
        file = _safe(work,base+'receipt')
        ref = str(file)
        lines = _lines(_read(file))
        if not lines or not re.fullmatch(r'full8 \d+ reuse \d+',lines[0]):
            return []
        for line in lines:
            fields = line.split()
            if fields[:1] == ['partial']:
                if subset is not None or len(fields)<2:
                    return []
                subset = set(fields[1:])
            if fields[:1] == ['artifact'] and len(fields)==4:
                artifacts.setdefault(fields[1],[]).append(fields[2:])
        if subset is None:
            return []
        def log(key):
            try:
                return _read(_safe(work,base+key+'.log'))
            except (OSError,ValueError):
                return b''
    result = []
    counts = Counter()
    for pos,line in enumerate(lines,1):
        fields = line.split()
        if len(fields)<3 or fields[2] not in ('True','False'):
            continue
        name,rc,flag = fields[:3]
        key = name if first else name.removesuffix('.lean')
        counts[key]+=1
        if key not in rows or not _MODULE.fullmatch(key) or key in ('.','..'):
            continue
        if not first and (key not in subset or name!=key+'.lean'):
            continue
        if len(fields)!=(6 if first else 5) or not re.fullmatch('-?[0-9]+',rc):
            continue
        if first and not fields[5].isdigit():
            continue
        if not re.fullmatch(r'\d+(?:\.\d+)?', fields[4 if first else 3]):
            continue
        src,digest = rows[key]
        if digest!=fields[3 if first else 4]:
            continue
        path = PureWindowsPath(src)
        if not path.parts or path.parts[0]!='work' or path.suffix!='.lean':
            continue
        try:
            _safe(work, str(PureWindowsPath(*path.parts[1:])))
        except (ValueError,OSError,RuntimeError):
            continue
        ok = rc=='0' and flag=='True'
        if ok and not first:
            match = artifacts.get(name,[])
            if len(match)!=1 or match[0][0]!=digest or not _DIGEST.fullmatch(match[0][1]):
                continue
        error = ''
        if not ok:
            error = next((s[:500] for s in log(key).decode('utf8','replace').splitlines()
                          if re.search(r'\berror(?:\([^)]*\))?:',s)),f'rc={rc} artifact={flag}')
        result.append(dict(module=key,sha256=digest,ok=ok,source=src,batch=batch,
                           receipt=f'{ref}:{pos}',error=error))
        if first:
            result[-1]['source_batch'] = origins.get(key,batch)
    return [r for r in result if counts[r['module']]==1]
