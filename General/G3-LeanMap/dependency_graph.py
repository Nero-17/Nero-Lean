"""Read-only v13 graph snapshot. Readiness never confers write authorization."""
import hashlib,json,re,sqlite3
from pathlib import Path
from collections import defaultdict,deque
from contextlib import closing

def scan(text,include_code=False):
    # Hide nested Lean comments and string literals, preserving line boundaries.
    out=[]
    depth=0
    i=0
    while i<len(text):
        if text.startswith('/-',i):
            depth+=1
            i+=2
            out.append(' ')
        elif depth and text.startswith('-/',i):
            depth-=1
            i+=2
        elif depth:
            if text[i]=='\n': out.append('\n')
            i+=1
        elif text.startswith('--',i):
            i=text.find('\n',i)
            if i<0: break
        elif text[i]=='"':
            i+=1
            while i<len(text) and text[i]!='"':
                if text[i]=='\\': i+=1
                i+=1
            out.append(' ')
            i+=1
        else:
            out.append(text[i])
            i+=1
    code=''.join(out)
    names=set()
    for line in re.findall(r'(?m)^[ \t]*(?:(?:public|meta)\s+)*import\s+([^\n]+)',code):
        names.update(x for x in line.split() if x not in ('all','meta','import','public'))
    if include_code: return names,code
    return names, bool(re.search(r'\b(?:sorryAx|sorry|admit|axiom)\b',code))

def annotate(nodes):
    reverse=defaultdict(set)
    for k,n in nodes.items():
        for x in n['acceptance']:
            if x in nodes: reverse[x].add(k)
            else: n['flags'].append('unknown_dependency')
    # Iterative Kosaraju, preserving unaffected branches even with cycles.
    seen=set()
    order=[]
    for k in nodes:
        stack=[(k,False)]
        while stack:
            x,end=stack.pop()
            if end:
                order.append(x)
            elif x in nodes and x not in seen:
                seen.add(x)
                stack.append((x,True))
                stack.extend((y,False) for y in nodes[x]['acceptance'])
    seen.clear()
    for x in reversed(order):
        if x in seen: continue
        group=set()
        stack=[x]
        while stack:
            y=stack.pop()
            if y in seen: continue
            seen.add(y)
            group.add(y)
            stack.extend(reverse[y])
        if len(group)>1 or x in reverse[x]:
            for y in group: nodes[y]['flags'].append('cycle')
    unsafe={k for k,n in nodes.items() if n['flags'] or n['stage']!='returned'}
    queue=deque(unsafe)
    while queue:
        x=queue.popleft()
        for y in reverse[x]-unsafe:
            unsafe.add(y)
            queue.append(y)
    for k in order:
        n=nodes[k]
        n['pending']=[x for x in n['acceptance'] if x in unsafe or x not in nodes]
        if n['stage']=='returned' and n['pending']: n['flags'].append('returned_pending')
        n['flags']=sorted(set(n['flags']))
        n['ready']=n['stage'] in ('queued','review','verify') and not n['flags'] and not n['pending']
    for k in reversed(order):
        n=nodes[k]
        n['depth']=0 if 'cycle' in n['flags'] else 1+max((nodes[x]['depth'] for x in reverse[k] if x in unsafe and 'cycle' not in nodes[x]['flags']),default=0)
        n['unlocks']=sum(nodes[x]['pending']==[k] and not nodes[x]['flags'] and nodes[x]['stage'] in ('queued','review','verify') for x in reverse[k])
        n['priority']=100000*n['unlocks']+100*n['depth']+40*(n['kind']=='join')+50*(n['stage']=='review')

def load(work:Path)->dict:
    work=Path(work).resolve()
    db=work/'nero10-private/state.sqlite3'
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as con:
        con.execute('BEGIN')
        seq=con.execute('select coalesce(max(seq),0) from journal').fetchone()[0]
        d=json.loads(con.execute('select data from state').fetchone()[0])
    cards=d['v12']['cards']
    cases=d['v11']['cases']
    isolated=set(d.get('v13_partition',{}).get('isolated',[]))
    gate=d.get('handoff12',{}).get('config',{}).get('gate',{})
    if not gate and (work/'v10-input.json').is_file():
        gate=json.loads((work/'v10-input.json').read_text()).get('gate',{})
    admitted=all(gate.get(x) is True for x in ('hard','frozen','downstream')) and bool(gate.get('evidence')) and float(gate.get('frs',0))>=80
    nodes={}
    codes={}
    mods=defaultdict(set)
    required=defaultdict(set)
    for k,t in d['tasks'].items():
        card=cards.get(k,{})
        case=cases.get(k,{})
        stage=case.get('stage',t['state'])
        source=case.get('source') or card.get('output') or t.get('ticket',{}).get('output') or ''
        path=work.parent/source if source.startswith('work/') else work/source
        sha=case.get('sha256','')
        module=case.get('module') or path.stem
        mods[module].add(k)
        flags=[]
        names=set()
        if k in isolated: flags.append('isolated')
        if case:
            if not re.fullmatch('[a-f0-9]{64}',sha): flags.append('missing_sha256')
            if stage=='returned' and (not case.get('receipt') or not case.get('path') or [x.get('actor') for x in case.get('reviews',[])]!=case['path']): flags.append('old_signature')
            if case.get('ref') not in (source+'#'+sha,source+'#'+sha.upper()): flags.append('ref_mismatch')
            evidence=t.get('evidence','')
            if evidence!=case.get('ref') and not (k not in cards and evidence.lower().endswith('@'+sha[:16])): flags.append('old_signature')
            try:
                raw=path.read_bytes()
                if hashlib.sha256(raw).hexdigest()!=sha: flags.append('sha256_mismatch')
                else:
                    names,codes[k]=scan(raw.decode('utf-8-sig'),True)
                    bad=re.search(r'\b(?:sorryAx|sorry|admit|axiom)\b',codes[k])
                    if bad: flags.append('source_placeholder')
            except (OSError,UnicodeError): flags.append('missing_source')
        elif stage=='delivered': flags.append('missing_case')
        deps=set(t.get('spec',{}).get('deps',[]))|set(card.get('deps',[]))
        if card.get('conditional_for'): required[card['conditional_for']].add(k)
        if card.get('projection_of'): required[k].add(card['projection_of'])
        historical={x['id']:x.get('evidence','') for x in card.get('historical_interfaces',[]) if x.get('done') and x.get('evidence')}
        required[k].update(x for x in card.get('signed_input_ids',[]) if x in d['tasks'] or x not in historical)
        nodes[k]=dict(paper_source=card.get('source',t.get('source','')),witness=card.get('witness',''),frozen_inputs=card.get('inputs',t.get('ticket',{}).get('inputs','')),seconds=card.get('seconds',300),historical_inputs=historical,kind=card.get('kind','legacy'),module=module,sha256=sha,path=str(path),stage=stage,deps=sorted(deps),flags=flags,names=names)
    for k,n in nodes.items():
        names=n.pop('names')
        if len(mods[n['module']])>1: n['flags'].append('duplicate_module')
        n['imports']=sorted({x for name in names for x in mods.get(name,())})
        n['external_imports']=sorted(names-mods.keys())
        n['acceptance']=sorted(set(n['deps'])|set(n['imports'])|required[k])
    references(nodes,codes)
    refresh({'nodes':nodes})
    return dict(paused=d.get('paused',True),writer=d['v11'].get('verifier'),writer_id=d['v12'].get('verifier_id'),admitted=admitted,project=d['project'],version=d['version'],seq=seq,nodes=nodes)

def refresh(graph):
    nodes=graph['nodes']
    for n in nodes.values():
        n['flags']=[x for x in n['flags'] if x not in ('cycle','returned_pending','import_pending','unknown_dependency')]
    # Keep the import-only closure separate from the stricter combined gate.
    consumers=defaultdict(set)
    for k,n in nodes.items():
        for x in n['imports']: consumers[x].add(k)
    waiting={k for k,n in nodes.items() if n['stage']!='returned'}
    queue=deque(waiting)
    while queue:
        x=queue.popleft()
        for y in consumers[x]-waiting:
            waiting.add(y)
            queue.append(y)
    for k,n in nodes.items():
        n['import_pending']=k in waiting and n['stage']=='returned'
        if n['import_pending']: n['flags'].append('import_pending')
    annotate(nodes)
    return graph

def route(graph,limit=30):
    """Advisory only. An unresolved risk yields a repair/review request, never permission."""
    nodes=graph['nodes']
    plans={}
    costs={}
    for k,n in nodes.items():
        if n['stage'] in ('running','reserved'): continue
        if n['ready'] or (set(n['flags'])-{'returned_pending','import_pending'} or n['stage']=='blocked'):
            costs[k]=max(1,int(n.get('seconds',300) or 300)//(4 if n['stage']=='review' else 1))
            plans[k]={'id':k,'partners':set(),'targets':set(),'bundles':[]}
    for target,n in nodes.items():
        p=set(n['pending'])
        if not p or not p.issubset(plans) or set(n['flags'])-{'returned_pending','import_pending'}: continue
        if not all(nodes[x]['ready'] for x in p): continue
        for k in p:
            plans[k]['partners'].update(p-{k})
            plans[k]['targets'].add(target)
            plans[k]['bundles'].append({'target':target,'requires':sorted(p),'seconds':sum(costs[x] for x in p)})
    for k,r in plans.items():
        n=nodes[k]
        if 'cycle' in n['flags'] or n['stage']=='blocked' or 'isolated' in n['flags']: team='repair'
        elif n['flags'] or n['stage'] in ('review','verify'): team='audit'
        elif n['kind']=='join': team='join'
        elif n['kind']=='support' or n.get('historical_inputs'): team='reuse'
        elif n['depth']>1 or n['unlocks']: team='critical'
        else: team='core'
        benefit=sum((2 if nodes[b['target']]['kind']=='join' else 1)*900/(300+b['seconds']) for b in r['bundles'])
        score=round(benefit*100+n['depth']*4+900/costs[k]+20*(team in ('join','audit'))+30*('cycle' in n['flags']),4)
        r.update(team=team,score=score,partners=sorted(r['partners']),targets=sorted(r['targets']),
                 reason=n['flags'] or [n['stage'],n['kind']],seconds=costs[k],ready=n['ready'])
    return sorted(plans.values(),key=lambda r:(-r['score'],r['id']))[:max(0,limit)]

def declarations(code):
    # Lexical hints only. Exclude private/local declarations and count namespace frames.
    stack=[]
    found=set()
    for line in code.splitlines():
        m=re.match(r'^\s*(namespace|section|end)\b(?:\s+([\w.\x27]+))?',line)
        if m:
            op,name=m.groups()
            if op=='end':
                if stack: stack.pop()
            else: stack.append(name if op=='namespace' else '')
            continue
        m=re.match(r'^\s*(?:@\[[^]]+\]\s*)*(?:(?:noncomputable|public|protected|unsafe)\s+)*(?:theorem|lemma|def|abbrev|structure|inductive|class|opaque)\s+([\w.\x27]+)',line)
        if m:
            name=m.group(1)
            found.add(name[7:] if name.startswith('_root_.') else '.'.join(filter(None,stack+[name])))
    return found

def references(nodes,codes):
    owners=defaultdict(set)
    for k,n in nodes.items():
        n['declarations']=sorted(declarations(codes.get(k,'')))
        for name in n['declarations']: owners[name].add(k)
    for k,n in nodes.items():
        n['name_review']={x:sorted(owners[x]-{k}) for x in n['declarations'] if len(owners[x])>1}
        tokens=set(re.findall(r"[\w']+(?:\.[\w']+)*",codes.get(k,'')))
        n['reference_candidates']={}
        for x in n['imports']:
            hit=[name for name in nodes[x]['declarations'] if name in tokens or name.split('.')[-1] in tokens]
            if hit: n['reference_candidates'][x]=hit
        n['reference_evidence']='lexical_only'
