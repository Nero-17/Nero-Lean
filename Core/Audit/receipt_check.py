"""Read-only reconciliation. A receipt never authorizes publication or retry."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import hashlib
import tarfile


def rows(data, results=False):
    for n, line in enumerate(data.splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split()
        if results and len(parts)==3 and parts[2]=='False':
            yield (parts[0],parts[1],None), parts[2]
            continue
        if (len(parts) != 3 + int(results) or
                not re.fullmatch('[a-fA-F0-9]{64}', parts[-1]) or
                (results and parts[2] not in ('True', 'False'))):
            raise ValueError(f'check ledger format or incomplete line {n}')
        yield (parts[0], parts[1], parts[-1].lower()), parts[2] if results else None


def verify_archive(folder, key, digest):
    b, name, raw = key
    if not re.fullmatch(r'[A-Za-z0-9_-]+',b):
        return "bad_batch"
    path = folder / (b+'.tgz')
    if not path.is_file() or path.is_symlink():
        return "no_archive"
    with tarfile.open(path, 'r:gz') as t:
        files = [x for x in t if Path(x.name).name == name+'.lean']
        if len(files)!=1 or not files[0].isfile() or files[0].size>16*1024**2:
            return "ambiguous"
        x = t.extractfile(files[0]).read()
    if hashlib.sha256(x).hexdigest()!=raw:
        return "dispatch_mismatch"
    if hashlib.sha256(x.replace(b'\r\n', b'\n')).hexdigest()==digest:
        return "crlf_to_lf"
    return "other_change"


def reconcile(sent, got, batch=None, folder=None):
    order = {}
    by_name = defaultdict(list)
    receipts = defaultdict(list)
    for key, _ in rows(sent):
        if key in order:
            raise ValueError(f'duplicate dispatch key {key}')
        order[key] = len(order)
        by_name[key[1]].append(key)
    for key, verdict in rows(got, True):
        receipts[key].append(verdict)
    def state(key):
        v = receipts.get(key, [])
        return ('missing' if not v else 'conflict' if len(set(v)) > 1 else
                'pass' if v[0] == 'True' else 'fail')
    compared = defaultdict(list)
    checks = []
    if folder:
        index = defaultdict(list)
        for k in order:
            index[k[:2]].append(k)
        for k in list(receipts):
            if k in order or not k[2] or len(index[k[:2]])!=1:
                continue
            original = index[k[:2]][0]
            why = verify_archive(folder,original,k[2])
            compared[original].append(why)
            checks.append((k,why))
            if why=='crlf_to_lf':
                receipts[original].extend(receipts.pop(k))
    out = []
    for key in order:
        b, name, digest = key
        if batch is not None and batch != b:
            continue
        if batch is None and not any(w!='crlf_to_lf' for w in compared.get(key,[])) and state(key) in ('pass','fail') and len(receipts[key]) == 1:
            continue
        last = by_name[name][-1]
        same = [k[0] for k in by_name[name] if order[k] > order[key] and
                k[2] == digest and state(k) == 'pass']
        out.append(dict(batch=b, name=name, original=state(key), transport=compared.get(key),
                        repeats=max(0,len(receipts.get(key, []))-1),
                        same_hash_later_pass=same, latest=last[0],
                        changed=last[2] != digest, latest_result=state(last)))
    if batch is not None and not out:
        raise ValueError('unknown batch')
    return dict(items=out, archive_counts=dict(Counter(why for k,why in checks)),
                review=[(k[0],k[1],v) for k,v in checks if v!='crlf_to_lf'], latest_counts=dict(Counter(r['latest_result'] for r in out)),
                unmatched_receipts=[k for k in receipts if k not in order and
                                    (batch is None or k[0] == batch)])


def test():
    a, b = 'a'*64, 'b'*64
    sent = f'1 x {a}\n1 y {a}\n1 z {b}\n2 x {a}\n2 y {b}\n'
    got = f'2 x True {a.upper()}\n2 y True {b}\n1 z False {b}\n1 z True {b}\n3 t True {a}'
    x,y,z = reconcile(sent, got, '1')['items']
    assert x['same_hash_later_pass'] == ['2'] and x['original'] == 'missing'
    assert y['changed'] and not y['same_hash_later_pass']
    assert z['original']=='conflict' and z['repeats']==1
    assert reconcile(sent, '1 x False', '1')['items'][0]['original']=='missing'
    assert len(reconcile(sent, got)['unmatched_receipts'])==1
    assert reconcile(sent, '')['latest_counts']=={'missing':5}
    for bad in (sent+sent, '1 x aa'):
        try:
            reconcile(bad, got)
        except ValueError:
            continue
        raise AssertionError('malformed or duplicate input')
    import tempfile,io
    with tempfile.TemporaryDirectory() as td:
        raw=b"abc\r\n"
        with tarfile.open(Path(td)/"1.tgz","w:gz") as t:
            info=tarfile.TarInfo("x.lean")
            info.size=len(raw)
            t.addfile(info,io.BytesIO(raw))
        d=lambda data: hashlib.sha256(data).hexdigest()
        assert verify_archive(Path(td),('1','x',d(raw)),d(b"abc\n"))=="crlf_to_lf"
        assert verify_archive(Path(td),('1','x',d(raw)),d(b"abc"))=="other_change"
        assert verify_archive(Path(td),('1','x',a),d(b"abc\n"))=="dispatch_mismatch"
    print('OK')


if __name__=='__main__':
    p = argparse.ArgumentParser()
    p.add_argument('paths', type=Path, nargs='*')
    p.add_argument('--batch')
    p.add_argument('--archives',type=Path)
    p.add_argument('--test', action='store_true')
    args = p.parse_args()
    if args.test:
        test()
    else:
        if len(args.paths) != 2:
            p.error('provide dispatch and receipt files')
        contents = [f.read_bytes() for f in args.paths]
        result = reconcile(*(x.decode('utf-8-sig') for x in contents), args.batch,args.archives)
        if any(x != f.read_bytes() for x,f in zip(contents,args.paths)):
            p.error('ledgers changed, re-read')
        print(json.dumps(result,ensure_ascii=False))
