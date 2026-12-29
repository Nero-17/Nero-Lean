"""Writer-only classification. The engine separately authenticates every success and repair."""
import re
_SOURCE_ERROR=re.compile(r'\.lean:\d+:\d+: error(?:\(lean\.[A-Za-z0-9_.]+\))?:\s*(.*)')
_MATH=re.compile(
    r'invalid alternative name|alternative .+ has not been provided|invalid case name|case .+ not found|type mismatch|failed to synthesize|unsolved goals|tactic|unknown identifier|expected type|'
    r'invalid field|application mismatch|declaration has metavariables|unknown constant|'
    r'unexpected token|invalid argument|function expected|invalid projection|invalid constructor|'
    r'proof of|not a proposition|invalid dotted|failed to prove\b|failed to close (?:the )?goal|'
    r'no goals to be solved|no goals|no applicable tactics|did not close|did not find instance|'
    r'failed to find a rewriting|did not find instance of the pattern|failed to rewrite|'
    r'unsolved metavariables|failed to infer|failed to unify|don.t know how to synthesize|'
    r'insufficient number of fields|ambiguous term|invalid binder|invalid syntax|unexpected identifier|'
    r'unexpected end of input|unknown tactic|unknown namespace|unknown field|'
    r'`?(?:dsimp|simp|omega|linarith|positivity|ring|norm_num|aesop|grind|exact|rewrite|apply|cases|induction)`? (?:failed|made no progress|did not)')
_CONTRACT=re.compile(r'frozen declaration mismatch|wrong declaration|witness type mismatch|'
    r'unauthorized axioms|unauthorized access|access denied by policy|invalid approval|forbidden declaration|sorry|drift|unapproved|policy changed|type mismatch.*strict_check|'
    r'receipt mismatch|signature mismatch|untrusted evidence|missing contract|invalid proof of|'
    r'strict approval|not authorized|declaration mismatch')
_INFRA=re.compile(r'\btimeout\b|timed out|out of memory|cannot allocate|no space left|resource temporarily|'
    r'killed|input/output error|missing data file|unknown module|object file .* does not exist|kernel exception|'
    r'bad import|unknown package|invalid object|failed to read|could not read|cannot open|no such file|'
    r'permission denied|stack overflow|maximum recursion|heartbeats|interrupted|segmentation fault|failed to load|'
    r'process exited|unexpected kernel|internal exception|unknown option')
def classify(r):
    err=str(r.get('first_error','')).strip().lower()
    steps=r.get('steps',[])
    if err=='stopped': return 'stopped'
    if r.get('ok') is True: return 'pass'
    line=_SOURCE_ERROR.search(err)
    msg=line.group(1) if line else err
    if _CONTRACT.search(msg): return 'contract'
    if r.get('status')=='busy' or _INFRA.search(msg): return 'infra'
    if steps and type(steps[-1].get('rc')) is int and (steps[-1]['rc']<0 or steps[-1]['rc'] in (124,137,143)):
        return 'infra'
    if len(steps)==2 and steps[-1].get('stage')=='audit':
        if re.search(r'invalid alternative name|alternative .+ has not been provided|invalid case name|case .+ not found|type mismatch|application type mismatch|unknown identifier|failed to synthesize',msg):
            return 'contract'
        return 'audit'
    if r.get('status')=='rejected': return 'contract'
    if len(steps)==1 and steps[0].get('stage')=='compile' and type(steps[0].get('rc')) is int and steps[0]['rc']==1 and line and _MATH.search(msg):
        return 'math'
    return 'unknown'

_BOUNDARY=re.compile(r'\.lean:\d+:\d+:|(?:^|\s)(?:error|warning|info):',re.I)

def excerpt(text,first):
    """Read only the authenticated first diagnostic. Client must redact before dispatch."""
    lines=text.splitlines()
    i=lines.index(first)
    out=[first]
    for line in lines[i+1:i+6]:
        if not line.strip() or _BOUNDARY.search(line) or any(ord(c)<32 for c in line):
            break
        out.append(line)
    return '\n'.join(out)[:600]
