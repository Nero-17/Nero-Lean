"""Portable LeanPilot 1–3 template, diagnostic and rewrite functions for trusted inputs."""
from contextlib import closing
import hashlib, json, re, sqlite3, time

ALLOWED={'Classical.choice','propext','Quot.sound'}
def read(p): return p.read_text(encoding='utf8')
def write(p,s): p.write_text(s,encoding='utf8')
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def split_answer(s):
    chunks=re.split(r'(?m)^@@([^\s]+)[ \t]*\r?\n',s.strip())
    if chunks[0].strip() or len(set(chunks[1::2]))!=len(chunks[1::2]):
        raise ValueError('Use unique @@name lines without a preamble')
    return {k:v.strip() for k,v in zip(chunks[1::2],chunks[2::2])}
def job(d):
    c=json.loads(read(d/'job.json'))
    t=read(d/'template.txt')
    if re.findall(r'\{\{(\w+)\}\}',t)!=c['targets'] or len(set(c['targets']))!=len(c['targets']):
        raise ValueError('Template and target list differ')
    return c,t
def prompt(d,context='short'):
    c,t=job(d)
    return ('Reference only:\n'+read(d/(context+'.txt'))+'\n\nMathematical hints: '+c['hint']+
            '\n\nFill each {{name}} in this template.\n'+t)
def render(d,answers):
    c,t=job(d)
    if set(answers)!=set(c['targets']): raise ValueError('Wrong target set')
    for k,v in answers.items():
        if not v or re.search(r'\b(sorry|sorryAx|admit|axiom|unsafe|native_decide|run_tac|run_cmd|elab|macro|syntax|set_option|theorem|lemma|def|opaque|instance|import|namespace|end|example|initialize)\b|#|\{\{',v):
            raise ValueError('Body outside the supported fragment: '+k)
        if any(l and not l[0].isspace() for l in v.splitlines()[1:]):
            raise ValueError('Unexpected top-level line in '+k)
        t=t.replace('{{'+k+'}}',v)
    return t.rstrip()+'\n'+''.join('#print axioms '+c['namespace']+'.'+k+'\n' for k in c['targets'])
def parse(log,ns,targets):
    good=[]
    for k in targets:
        name=re.escape(ns+'.'+k)
        match=re.findall("'"+name+r"' depends on axioms:\s*\[([^\]]*)\]",log)
        clean=len(match)==1 and set(map(str.strip,match[0].split(',')))<=ALLOWED
        if len(re.findall(r"(?m)^'"+name+r"' (?:does not depend on any axioms|depends on axioms:)",log))==1 and (clean or ("'"+ns+'.'+k+"' does not depend on any axioms") in log):good.append(k)
    return good
def diagnostics(log):
    # Retain the first error header, its immediate explanation and goal.
    e=re.split(r'(?m)(?=^\S+\.lean:\d+:\d+: (?:error|warning))',log)
    block=next((x for x in e if re.match(r'^\S+\.lean:\d+:\d+: error',x)),None)
    if not block:return log[:800]
    lines=block.splitlines()
    goal=next((x for x in lines if x.startswith('⊢')),None)
    if 'unsolved goals' in lines[0] and goal:return lines[0]+'\n'+goal+'\n'
    return '\n'.join(lines[:8])[:900]+'\n'

def repair(bodies,log):
    """Optional pattern rewrites learned from the pilot. Always recheck the result."""
    out=dict(bodies)
    for k,v in bodies.items():
        if 'Function expected at' in log and '1 *' in log:
            # A typed hypothesis already fixes the ambiguous matrix multiplication.
            v=re.sub(r'(?m)^([ ]+)change [^\n]*\(1 \* \w+\)[^\n]* at (\w+)\n\1simpa only \[one_mul\] using \2$',
                     r'\1simpa only [Option.elim_none, Matrix.one_mul] using \2',v)
        if 'Expected type must not contain free variables' in log:
            v=v.replace('(by decide)', '(by simp)')
        out[k]=v
    return out

def convert(s,n,compact):
    if n<1: raise ValueError('invalid line')
    start=sum(len(r) for r in s.splitlines(keepends=True)[:n-1])
    m=re.match(r'  obtain ⟨([^⟨⟩]+)⟩ :=\s*([^\n]+(?:\n    [^\n]+)*)\n',s[start:])
    if not m:raise ValueError('use the first line of a flat, independent obtain tactic')
    ns=[x.strip() for x in m[1].split(',')]
    if not all(re.fullmatch(r"[\w']+",v) and v!='_' for v in ns):raise ValueError('expected named binders')
    if len(ns)<2: raise ValueError('need two binders')
    term=' '.join(t.strip() for t in m[2].splitlines())
    if 'remainingProof' in s:raise ValueError('name collision')
    rows=[]
    for i,x in enumerate(ns[:-1]):
        src='('+term+')' if not i else 'remainingProof'
        target='remainingProof' if i+2<len(ns) else ns[-1]
        if compact:
            rows.append(('  refine ' if not i else '    ')+src+'.elim fun '+x+' '+target+' =>')
        else:
            rows.extend(['  refine '+src+'.elim ?_',f'  intro {x} {target}'])
    if compact:rows[-1]+=' ?_'
    return s[:start],'\n'.join(rows)+'\n',s[start+m.end():]

def generate(s,first,shape):
    start=sum(len(r) for r in s.splitlines(keepends=True)[:first-1])
    pair=re.match(r'  obtain ⟨([^⟨⟩]+)⟩\s*:=\s*([^\n]+)\n  refine ⟨([^⟨⟩]+)⟩[ \t]*\n',s[start:])
    if not pair:raise ValueError('Expected a top-level obtain followed by matching refine')
    lhs,rhs=[[x.strip() for x in pair[i].split(',')] for i in (1,3)]
    if lhs[:-1]!=rhs[:-1] or rhs[-1]!='?_' or not all(re.fullmatch(r"[\w']+",v) for v in lhs):
        raise ValueError('Variables differ or the result does not have one final hole')
    spans=shape.split(',')
    if not all(re.fullmatch('[EA][1-9][0-9]*',item) for item in spans):raise ValueError('Use e.g. E3,A2')
    if sum(int(x[1:]) for x in spans)!=len(lhs)-1: raise ValueError('shape length')
    kinds=''.join(x[0]*int(x[1:]) for x in spans)
    if not kinds.startswith('E') or len(kinds)!=len(lhs)-1:raise ValueError('Check the length of the shared prefix')
    answer=['  refine Exists.imp ?_ ('+pair[2].strip()+')','  intro '+lhs[0]]
    off=1
    for m in re.finditer('E+|A+',kinds[1:]):
        n=len(m[0])
        if m[0][0]=='E':
            if n==1:answer.extend(['  apply Exists.imp','  intro '+lhs[off]])
            else:answer.extend([f'  iterate {n} (apply Exists.imp; intro)','  rename_i '+' '.join(lhs[off:off+n])])
        else:answer.append('  '+(f'iterate {n} ' if n>1 else '')+'apply And.imp_right')
        off+=n
    answer+=['  intro '+lhs[-1]]
    return s[:start],'\n'.join(answer)+'\n',s[start+pair.end():]

err=re.compile(r'(?m)^([^\n]+?\.lean):(\d+):(\d+): error(?:\([^)]+\))?:[ \t]*(.*)$')
def extract(s):
    m=err.search(s)
    if not m:return None
    rest=re.split(r'(?m)^.*?\.lean:\d+:\d+: (?:warning|error|info)',s[m.end():],1)[0]
    goal=re.search(r'(?m)^⊢ (.+(?:\n[ \t]+[^\n]+)*)',rest)
    return int(m[2]),int(m[3]),m[4].strip(),' '.join(goal[1].split()) if goal else '',(' '.join(rest.strip().split())[:220] if not goal else '')
def route(log,diag):
    if not diag:return 'timeout' if 'timeout' in log.lower() else 'inspect'
    s=diag[2].lower()
    for key,words in [('profile',['timeout','heartbeats','recursion depth']),('lookup',['unknown','invalid field','module']),('instance',['synthesize','instance']),('rewrite',['rewrite','pattern']),('types',['mismatch','expected','application type']),('close',['unsolved goals','simp made no progress','tactic '])]:
        if any(w in s for w in words):return key
    return 'inspect'
def seen(db,k,version):
    with closing(sqlite3.connect(db,timeout=1)) as c, c:
        c.execute('CREATE TABLE IF NOT EXISTS seen(k TEXT PRIMARY KEY,n INTEGER,v TEXT,t REAL)')
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT n,v,t FROM seen WHERE k=?',(k,)).fetchone()
        if row and time.time()-row[2]>3600:row=None
        n=(row[0] if row else 0)+1
        c.execute('INSERT OR REPLACE INTO seen VALUES(?,?,?,?)',(k,n,version,time.time()))
        return n,bool(row and row[1]==version)
def choose(goal):
    choices=['assumption','rfl','simp_all only []']
    if re.search('[≤≥<>ℕℤ]',goal):choices+=['omega','linarith']
    if '=' in goal:choices+=['simp','ring']
    return choices+['norm_num','simp_all','grind (splits := 1)']
def edit(raw,d,tac):
    i=d[0]-1
    lines=raw.decode().splitlines(keepends=True)
    if i<0 or i>=len(lines):return
    line=lines[i].rstrip('\r\n')
    if '--' in line or '/-' in line:return
    if re.search(r'(?:^|\s|[(:=])by\s*$',line):
        pad=len(line)-len(line.lstrip())
        j=i+1
        while j<len(lines) and (not lines[j].strip() or len(lines[j])-len(lines[j].lstrip())>pad):j+=1
        while j>i+1 and not lines[j-1].strip():j-=1
        if j==i+1 or j>i+20:return
        last=lines[j-1].rstrip('\r\n')
        if last.endswith((')',',','⟩',']','}')) or '--' in last:return
        if line.lstrip().startswith('· '):pad+=2
        indent=len(lines[i+1])-len(lines[i+1].lstrip())
        if indent<=pad or any(u.strip() and len(u)-len(u.lstrip())<indent for u in lines[i+1:j]):return
        lines[j-1]=last+'\n'+' '*indent+tac+'\n'
        return ''.join(lines).encode(),f'after L{j}'
    if re.fullmatch(r' +(?:simp|simp_all|ring|omega|linarith|norm_num|assumption|rfl|trivial|aesop)(?: \[[^\]]*\])?',line):
        lines[i]=line[:len(line)-len(line.lstrip())]+tac+'\n'
        return ''.join(lines).encode(),f'replace L{i+1}'

def portfolio(tactics):
    return 'first '+' '.join(f'| (trace "LP3_PICK_{i}"; '+t+'; done)' for i,t in enumerate(tactics))
