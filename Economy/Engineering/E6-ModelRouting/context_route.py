"""Read-only advice using nonprivate, pre-reviewed paired wall-clock measurements.
Do not send text, paths or credentials. Evidence is attested by the caller, not fetched.
handoff_s includes all incremental preparation, transfer and decoding. uncertainty_s
bounds the paired timing error including clock precision. No token-to-time conversion.
"""
import json
import math
import re
import sys

_FIELDS={'reviewed_bytes','max_bytes','task_bytes','frozen','lossless_direct','parent_rewrite',
         'comparable','evidence_read','evidence_sha256','handoff_s','pull_s','uncertainty_s'}
_FLAGS={'frozen','lossless_direct','parent_rewrite','comparable','evidence_read'}


def _need(ok):
    if not ok: raise ValueError('invalid metrics')


def _number(x):
    return type(x) in (int,float) and 0<=x<=1e12 and math.isfinite(x)


def _unique(pairs):
    d=dict(pairs)
    _need(len(d)==len(pairs))
    return d


def _split(sizes,limit):
    groups=[]
    oversized=[]
    batch=[]
    total=0
    for i,b in enumerate(sizes,1):
        if batch and (total+b>limit or len(batch)==64):
            groups.append(batch)
            batch=[]
            total=0
        if b>limit:
            oversized.append(i)
        else:
            batch.append(i)
            total+=b
    if batch: groups.append(batch)
    return dict(batches=groups,review=oversized)


def recommend(metrics):
    """Pure advisory function. Batch positions are one-based. Repack each split using packed_context."""
    m=metrics
    _need(type(m) is dict and set(m)<=_FIELDS)
    _need(all(type(m[k]) is bool for k in _FLAGS if k in m))
    limit=m.get('max_bytes',16384)
    _need(type(limit) is int and 512<=limit<=16384)
    n=m.get('reviewed_bytes')
    _need(n is None or type(n) is int and 0<n<=2**53)
    sizes=m.get('task_bytes',[])
    _need(type(sizes) is list and len(sizes)<=4096 and all(type(b) is int and 0<b<=2**53 for b in sizes))
    if 'evidence_sha256' in m:
        _need(isinstance(m['evidence_sha256'],str) and re.fullmatch('[0-9a-f]{64}',m['evidence_sha256']))
    hand=m.get('handoff_s',[])
    pull=m.get('pull_s',[])
    _need(all(type(a) is list and len(a)<=4096 and all(_number(x) for x in a) for a in (hand,pull)))
    uncertainty=m.get('uncertainty_s')
    _need(uncertainty is None or _number(uncertainty))
    def default(reason,**more):
        return dict(route='pull',reason=reason,**more)
    if (n and n>limit) or len(sizes)>64:
        if not sizes:
            return default('split_by_task_measure_each_packet',split=True)
        return default('split_by_task_recheck_actual_packed_bytes',split=True,**_split(sizes,limit))
    if not n or not m.get('frozen'):
        return default('reviewed_frozen_input_required')
    if m.get('parent_rewrite') is not False:
        return default('parent_rewrite_required_or_unknown')
    if not m.get('lossless_direct'):
        return default('lossless_direct_transfer_unconfirmed')
    if not (m.get('evidence_read') and m.get('evidence_sha256') and m.get('comparable')):
        return default('comparable_evidence_not_confirmed')
    if not hand or len(hand)!=len(pull) or uncertainty is None:
        return default('paired_timings_and_error_bound_required')
    # Round down after both operations to avoid a false positive at the boundary.
    lower=min(math.nextafter(math.nextafter(float(p)-float(h),-math.inf)-float(uncertainty),-math.inf)
              for p,h in zip(pull,hand))
    details=dict(pairs=len(hand),min_observed_saving_lower_s=lower)
    if lower<=0:
        return default('net_wall_time_saving_unconfirmed',**details)
    return dict(route='prefill',reason='all_paired_savings_exceed_error_bound',**details)


def main():
    try:
        raw=sys.stdin.buffer.read(262145)
        _need(0<len(raw)<=262144)
        result=recommend(json.loads(raw,object_pairs_hook=_unique))
    except (ValueError,TypeError,OverflowError,RecursionError):
        print('{"route":"pull","reason":"invalid_metrics"}')
        return 2
    print(json.dumps(result,allow_nan=False,separators=(',',':')))
    return 0


if __name__=='__main__':
    sys.exit(main())
