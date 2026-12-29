"""Internal task handoff, dependency fingerprints and GCE spool."""
import hashlib,json,time,sqlite3,secrets,os,uuid
from pathlib import Path
from contextlib import closing
from graphlib import TopologicalSorter

def digest(x):
    return hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def file_hash(root,name):
    p=(root/name).resolve(strict=True)
    if root not in p.parents or not p.is_file() or not p.stat().st_size:
        raise ValueError('invalid input')
    return hashlib.sha256(p.read_bytes()).hexdigest()

def plan(root,c):
    m=c['manifest']
    if digest(m)!=c['manifest_sha256'] or m['version']!=1:raise ValueError('manifest mismatch')
    ctx=[m[k] for k in ('project','environment','toolchain','adapter','build_args')]
    if not all(isinstance(x,str) and x.strip() for x in ctx[:4]) or not isinstance(ctx[-1],list):raise ValueError('context')
    graph={k:v['imports'] for k,v in m['modules'].items()}
    if not graph or any(not isinstance(v,list) or len(v)!=len(set(v)) or set(v)-graph.keys() for v in graph.values()):raise ValueError('graph')
    fp,passed,recheck={},{},[]
    for k in TopologicalSorter(graph).static_order():
        row=m['modules'][k]
        h=file_hash(root,row['source'])
        if h!=row['sha256']:raise ValueError('source drift '+k)
        fp[k]=digest([ctx,k,row['source'],h,[(d,fp[d]) for d in graph[k]]])
        try:
            hist=c['history'][k]
            raw=file_hash(root,hist['receipt'])
            if raw!=hist['sha256']:raise ValueError('receipt')
            r=json.loads((root/hist['receipt']).read_bytes())
            if (r['ok'] is not True or type(r['rc']) is not int or r['rc']!=0 or r['id']!=k or
                r['fingerprint']!=fp[k] or r['imports']!={d:passed[d] for d in graph[k]} or
                file_hash(root,r['artifact'])!=r['artifact_sha256']):raise ValueError('stale')
            passed[k]=raw
        except (OSError,ValueError,KeyError,TypeError):recheck.append(k)
    return dict(fingerprints=fp,reuse=list(passed),recheck=recheck)

def staff(root,c):
    with closing(sqlite3.connect(root/'staff8.sqlite',timeout=30)) as db, db:
        q=db.execute
        q('BEGIN IMMEDIATE')
        q('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,g TEXT,state TEXT,agent TEXT,token TEXT,until REAL,created REAL,evidence TEXT)')
        q("CREATE UNIQUE INDEX IF NOT EXISTS owner ON jobs(agent) WHERE state IN ('live','review')")
        q('CREATE TABLE IF NOT EXISTS events(ts REAL,op TEXT,id TEXT,agent TEXT,evidence TEXT)')
        now=time.time()
        q("UPDATE jobs SET state='review' WHERE state='live' AND until<=?",(now,))
        op=c['op']
        def field(k):
            v=c[k]
            if not isinstance(v,str) or not v.strip():raise ValueError(k)
            return v
        if op=='add':
            for key,group in c['tasks'].items():
                if not key.strip() or not group.strip():raise ValueError('task')
                q("INSERT OR IGNORE INTO jobs(id,g,state,created) VALUES(?,?,'ready',?)",(key,group,now))
                if q('SELECT g FROM jobs WHERE id=?',(key,)).fetchone()[0]!=group:raise ValueError('owner mismatch')
        elif op=='resolve':
            key=field('id')
            a=q("SELECT agent FROM jobs WHERE id=? AND state='review'",(key,)).fetchone()
            if not a:raise ValueError('not in review')
            state={'requeue':'ready','delivered':'submitted'}[c['decision']]
            q('INSERT INTO events VALUES(?,?,?,?,?)',(now,state,key,a[0],field('evidence')))
            q('UPDATE jobs SET state=?,agent=NULL,token=NULL,created=? WHERE id=?',(state,now,key))
        elif op in ('claim','beat','deliver'):
            a,g=field('agent'),field('group')
            current=q("SELECT id,token,g,state FROM jobs WHERE agent=? AND state IN ('live','review')",(a,)).fetchone()
            if current and current[2:]!=(g,'live'):raise ValueError('check prior lease')
            if op!='claim':
                if not current or current[:2]!=(field('id'),field('token')):raise ValueError('stale lease')
                if op=='deliver':
                    q("UPDATE jobs SET state='submitted',evidence=? WHERE id=?",(field('evidence'),current[0]))
                    q("INSERT INTO events VALUES(?,?,?,?,?)",(now,op,current[0],a,c['evidence']))
                    current=None
                else:q('UPDATE jobs SET until=? WHERE id=?',(now+120,current[0]))
            ready=[x[0] for x in q("SELECT id FROM jobs WHERE g=? AND state='ready' ORDER BY created,rowid LIMIT 3",(g,))]
            if not current and ready and q("SELECT count(*) FROM jobs WHERE state IN ('live','review')").fetchone()[0]<150:
                key=ready.pop(0)
                q("UPDATE jobs SET state='live',agent=?,token=?,until=? WHERE id=?",(a,secrets.token_hex(20),now+120,key))
                q('INSERT INTO events VALUES(?,?,?,?,?)',(now,'claim',key,a,field('ack')))
            lease=q("SELECT id,token,until FROM jobs WHERE agent=? AND state='live'",(a,)).fetchone()
            return dict(lease=lease,next=ready[:2])
        elif op!='status':raise ValueError(op)
        groups={}
        for g,state,n in q('SELECT g,state,count(*) FROM jobs GROUP BY g,state'):groups.setdefault(g,{})[state]=n
        live=sum(x.get('live',0) for x in groups.values())
        return dict(groups=groups,leases=live,shortfall=max(0,100-live),review=list(q("SELECT id,agent FROM jobs WHERE state='review'")),
            overdue=list(q("SELECT id,g FROM jobs WHERE state='ready' AND created<?",(now-60,))))

def inbox(service):
    """Only on the admitted GCE guest. Publish immutable SHA256.json by atomic rename."""
    root=service.root/'inbox8'
    root.mkdir(mode=0o700,exist_ok=True)
    if root.is_symlink() or (os.name=='posix' and (root.stat().st_uid!=os.getuid() or root.stat().st_mode & 0o022)):raise ValueError('unsafe inbox')
    for p in sorted(root.glob('*.json'))[:32]:
        service.check()
        try:
            if p.is_symlink() or p.stat().st_size>8388608:raise ValueError('invalid input')
            raw=p.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=p.stem:raise ValueError('hash')
            packet=json.loads(raw)
            if packet['version']!=1 or packet['review']!=service.pin or not packet['jobs']:raise ValueError('stale packet')
            result=service.request({'submit':packet['jobs']})
        except (KeyError,ValueError,TypeError,AttributeError,OverflowError,RecursionError) as e:
            result={'reject':str(e)}
        tmp=root/uuid.uuid4().hex
        tmp.write_text(json.dumps(result),encoding='utf8')
        os.replace(tmp,p.with_suffix('.ack'))
        os.replace(p,p.with_suffix('.reject' if 'reject' in result else '.queued'))

def command(s,cmd,decide):
    from queue_service import validate
    cfg=validate(s,decide(s))
    root=Path(cfg['root']).resolve(strict=True)
    if (root/'PAUSE').exists():raise ValueError('paused')
    if cmd['op']=='delta':
        if cmd['manifest']['project']!=cfg['project']:raise ValueError('project')
        return plan(root,cmd)
    home=root/('staff-'+digest([cfg['project'],cfg['revision']]))
    home.mkdir(mode=0o700,exist_ok=True)
    return staff(home,cmd)
