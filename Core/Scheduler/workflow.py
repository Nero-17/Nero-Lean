"""Build the work queue from a single immutable, human-reviewed paper map."""
import hashlib
import json
import socket
from graphlib import TopologicalSorter
from pathlib import Path
import auto
import knowledge
import outline_map
import pool
import strategy_selector

def require(ok, why):
    if not ok:
        raise ValueError(why)

def prepare(plan):
    outline = plan['paper']
    mapping = outline_map.compile_map(outline)
    data = plan['knowledge']
    knowledge.validate(data)
    rows = {t['id']: t for t in mapping['tasks']}
    graph = {i:t['deps'] for i,t in rows.items()}
    order = list(TopologicalSorter(graph).static_order())
    parents = {i:[] for i in rows}
    for i in order:
        for dep in graph[i]:
            parents[dep].append(i)
    weight = {}
    for i in reversed(order):
        weight[i] = rows[i]['seconds'] + max((weight[x] for x in parents[i]),default=0)
    review = plan['review']
    decision = auto.decide(review)
    require(review['revision']==outline['version'],'revision mismatch')
    owners = plan.get('owners',{})
    tasks = []
    modules = set()
    for i in order:
        t = rows[i]
        contract = t['contract']
        module = contract['module']
        require(module not in modules and module.strip(),'duplicate module')
        modules.add(module)
        require(set(contract)=={'module','targets','frozen_types','witnesses'} and
                contract['targets'] and len(set(contract['targets']))==len(contract['targets']) and
                set(contract['targets'])==set(contract['frozen_types']) and
                all(isinstance(v,str) and v.strip() for v in contract['frozen_types'].values()) and
                isinstance(contract['witnesses'],dict),'missing contract')
        group = owners.get(i,t['group'])
        require(group in mapping['managers'],'unknown subgraph owner')
        packet = {k:t[k] for k in ('target','source','inputs','hints','acceptance','output')}
        packet.update(knowledge=knowledge.select(data,t['uses']),
                      premises={d:rows[d]['contract'] for d in graph[i]})
        tasks.append(dict(id=i,group=group,priority=weight[i],deps=graph[i],
                          packet=packet,**contract))
    tasks.sort(key=lambda x:(-x['priority'],x['id']))
    return dict(decision=decision,counts=mapping['counts'],tasks=tasks,
                critical_seconds=max(weight.values()),ready=[t['id'] for t in tasks if not t['deps']])

def fingerprint(plan):
    raw=json.dumps(plan,sort_keys=True,allow_nan=False,separators=(',',':')).encode()
    return hashlib.sha256(raw).hexdigest()

def execute(plan, root, action, request):
    root = Path(root).resolve()
    if action in ('stop','status'):
        return pool.run(root,action,request)
    paper = plan['paper']
    review = plan['review']
    manifest = prepare(plan)
    pin = fingerprint(plan)
    require(request.get('plan_sha256')==pin,'unapproved plan')
    auto.host()
    require(paper['host']==socket.gethostname() and review.get('approved_gce_sandbox') is True,
            'wrong host or sandbox')
    require(manifest['decision']['action']=='ready' and review.get('evidence') and
            pool.digest(review['trial_log'])==review['trial_sha256'],'downstream evidence required')
    trial=json.loads(Path(review['trial_log']).read_bytes())
    require(trial.get('ok') is True and trial.get('version')==paper['version'] and
            trial.get('hostname')==paper['host'] and trial.get('declaration_verified') is True and
            [(step['stage'],step['rc']) for step in trial['steps']]==[('compile',0),('audit',0)],
            'invalid trial receipt')
    if action=='init':
        require(not any((root/k).exists() for k in ('.pool-stop','.lanes-stop','.nero14-stop')),'stopped')
        pool.run(root,'init',dict(plan_sha256=pin,project=paper['project'],version=paper['version'],
                 manager_id=paper['owner'],merger_id=paper['merger'],workers=paper['workers'],slots=paper['slots']))
        return pool.run(root,'feed',dict(plan_sha256=pin,manager_id=paper['owner'],tasks=manifest['tasks']))
    require(action!='feed','task list comes from the frozen map')
    if action=='verify':
        import lanes
        return lanes.run(root,request['actor_id'],request['policy_sha256'],request['jobs'],request['limit'],pin)
    if action=='enroll':
        for actor in request['actors']:
            require(actor['role']!='verifier' or actor['id']==paper['verifier'],'wrong verifier')
    return pool.run(root,action,request)

def packets(plan, ids):
    manifest=prepare(plan)
    by_id={t['id']:t for t in manifest['tasks']}
    require(ids and len(set(ids))==len(ids) and len(ids)<=64,'invalid batch')
    shared,items={},[]
    for i in ids:
        packet=dict(by_id[i]['packet'])
        definitions=packet.pop('knowledge')
        shared.update(definitions)
        items.append(dict(id=i,uses=list(definitions),**packet))
    result=dict(shared=shared,items=items)
    if manifest['decision']['action']=='ready' and plan['review'].get('auto_tactics') is True:
        result['suggestions']=strategy_selector.plan(items)
    return result
