"""Internal static desk. Call render again on each ledger snapshot. Optional loopback-only server via live()."""
import json, os, tempfile, re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from html import escape
from pathlib import Path

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf8', delete=False) as f:
        f.write(value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False))
    os.replace(f.name,path)

def utc(ts):
    return datetime.fromtimestamp(ts,timezone.utc).isoformat(timespec='seconds') if isinstance(ts,(float,int)) else '未知'

def h(v):
    return escape(str(v if v is not None else '未知'))

def render(graph:dict,out:Path,events:list)->dict:
    out=Path(out)
    nodes=graph['nodes']
    stamp={k:graph[k] for k in ('project','version','seq')}
    stamp['generated_utc']=datetime.now(timezone.utc).isoformat(timespec='seconds')
    groups=defaultdict(list)
    history=defaultdict(list)
    resources=[]
    changes=[]
    for e in events:
        item={k:e[k] for k in ('action','ts','task','actor','sha256','ok','token_usage','version','project') if k in e}
        item['utc']=utc(item.get('ts'))
        if any(e.get(k,stamp[k])!=stamp[k] for k in ('project','version')): continue
        changes.append(item)
        history[e.get('task')].append(item)
        if any(k in e for k in ('cpu_pct','memory_pct','queue','resources')):
            resources.append({k:e.get(k) for k in ('ts','cpu_pct','memory_pct','queue','resources','host','window_s')})
    gaps=[]; cards=[]; rows=[]
    counts=Counter()
    for tid,n in sorted(nodes.items(),key=lambda p:(-p[1].get('priority',0),p[0])):
        group=n['kind']
        groups[group].append(tid)
        counts[n['stage']]+=1
        gap=dict(id=tid,file=n['path'],module=n['module'],program=group,imports=n.get('imports',[]))
        gap.update({k:n.get(k,'') for k in ('statement','plain_statement','source','brief')})
        gaps.append(gap)
        digest=n.get('sha256')
        trail=[e for e in history[tid] if e.get('sha256')==digest and re.fullmatch('[0-9a-fA-F]{64}',digest or '')]
        author=verifier=reviewer=None
        state='未知'
        for e in trail:
            action=e.get('action')
            if action=='deliver':
                author=e.get('actor'); verifier=reviewer=None; state='已交稿'
            elif action=='verify':
                verifier=e.get('actor'); reviewer=None
                state='验算事件通过' if e.get('ok') is True else ('验算失败' if e.get('ok') is False else '未知')
            elif action=='review' and state=='验算事件通过':
                reviewer=e.get('actor') if e.get('ok') is True else None
        distinct=bool(author and verifier and reviewer and reviewer not in (author,verifier))
        review='不同账号已复核' if distinct else '待核对'
        card=dict(id=tid,sha256=digest,experiment_stage=n.get('experiment_stage'),stage=n['stage'],kind=group,author=author,verifier=verifier,reviewer=reviewer,
                  evidence=state,independent_actor=distinct,ready=n.get('ready'),priority=n.get('priority'),
                  conditional_for=n.get('conditional_for'),projection_of=n.get('projection_of'),historical_inputs=n.get('historical_inputs',{}),acceptance=n.get('acceptance',[]),external_imports=n.get('external_imports',[]),deps=n.get('deps',[]),pending=n.get('pending',[]),flags=n.get('flags',[]),events=trail)
        cards.append(card)
        fields=[tid,n['module'],group,n['stage']+(' / 实验 '+n['experiment_stage'] if n.get('experiment_stage') else ''),'就绪' if n.get('ready') else '待处理',n.get('priority'),
                ', '.join(card['pending']),author,state,reviewer,review,', '.join(card['flags'])]
        detail=json.dumps(dict(gap=gap,card=card),ensure_ascii=False,indent=2)
        links=' '.join('<a target="_blank" rel="noopener" href="'+url+'">'+label+'</a>' for label,url in n.get('_desk_links',[]) if re.fullmatch('/item/[0-9a-f]{64}',url) and label in ('源码','回执'))
        rows.append('<tbody><tr>'+''.join('<td>'+h(v)+'</td>' for v in fields)+'</tr><tr><td colspan="12"><details><summary>成果卡与依赖</summary>'+links+'<pre>'+h(detail)+'</pre></details></td></tr></tbody>')
    tracks=[dict(id=k,title=k,description='按证明角色分组',feeds=v) for k,v in groups.items()]
    summary={**stamp,'mode':'observe','accepted':None,'total':len(nodes),'stages':dict(counts),'ready':sum(n.get('ready') is True for n in nodes.values()),
             'resources':graph.get('resources') or (resources[-1] if resources else None),'html':str(out/'index.html')}
    summary['usage14']=usage14(out,graph['project'])
    write(out/'research/gaps.json',dict(gaps=gaps,tracks=tracks))
    write(out/'cards.json',{**stamp,'cards':cards})
    write(out/'desk.json',{**summary,'resource_history':resources,'events':changes,'groups':groups})
    write(out/'VERIFICATION.md',"""# 核验记录

冻结快照
\n""" + json.dumps(stamp,ensure_ascii=False) + """

按输入顺序读取desk.json事件，按任务与完整源码SHA256对照cards.json。交稿后重新计算验算与复核状态。不同账号仅描述交稿人、验算人之外出现了复核账号，独立身份及复核意见由原负责人核对。缺摘要的事件只保留在事件表。未标版本的事件由调用者保证同版。

原文覆盖、实际前驱接回、联合导入、公理与外引审计、完整构建、独立内核回放和干净重建均须另查正式回执。复现环境与命令依项目冻结记录。运行看板测试可在授权GCE脚本目录执行python3 -B -m unittest test_desk14。
""")
    write(out/'README.md',"""# 内部研究台

打开index.html，输入工单、模块、签收人或依赖。每次原账本更新后由原调用者重新调用render，页面每60秒重读静态快照。仅live命令启动127.0.0.1只读服务。前台按Ctrl+C、发送SIGTERM或创建输出目录下的.review_dashboard-stop可停止，保留停止文件时无法重启。用SSH本地端口转发访问，端口默认14140。源码与回执仅在实时服务提供，按冻结摘要核实。desk.json保存事件和资源记录，cards.json保存分工与证据。见[核验说明](VERIFICATION.md)。

借鉴[Goldbach](https://github.com/CGandGameEngineLearner/goldbach-proofs)研究台、骨架分工与交叉复核。research/gaps.json兼容清单外层及常用字段，imports保留内部任务编号，tracks按工种分组，缺失命题留空。未接入社区提交、CI和积分系统。按[成果规范](https://github.com/OurGoldbachProofs/math-repository-standard)分离成果与核验记录。原创性、论文、发布与贡献归属另审。
""")
    write(out/'index.html','''<!doctype html><html lang="zh"><meta charset="utf-8"><meta http-equiv="refresh" content="60">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>NeroLean 14 · 研究台</title>
<style>body{font:15px system-ui;margin:3%;color:#173849;background:#f2f6f7}table{width:100%;background:white;border-collapse:collapse}th,td{padding:8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{background:#174b52;color:white}tbody{border-bottom:1px solid #c5d8da}input{width:80%;padding:12px;margin-bottom:16px}summary{color:#087265;cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-width:88vw}</style>
<h1>'''+h(stamp['project'])+' · 证明研究台</h1><p>'+h(stamp['version'])+' · 快照 '+h(stamp['seq'])+' · '+stamp['generated_utc']+
        '</p><p>只读观察模式 · 阶段来自历史账本，原文接回数未知。没有同摘要新凭证的工单只显示历史阶段。</p><h2>共 '+str(len(nodes))+' 项　就绪 '+str(summary['ready'])+'</h2><p>'+h(dict(counts))+'</p><p>资源记录 '+'<pre>'+h(json.dumps(summary['resources'],ensure_ascii=False,indent=2) if summary['resources'] else None)+'</pre>'+'''</p><details><summary>独立首回合实测用量 · 缓存已计入输入</summary><pre>'''+h(json.dumps(summary['usage14'],ensure_ascii=False,indent=2))+'''</pre></details>
<input id="filter" placeholder="搜索工单、模块、角色、贡献者、依赖或摘要" aria-label="检索"><output></output>
<table><thead><tr>'''+''.join('<th>'+s+'</th>' for s in '工单 模块 分组 阶段 就绪 优先级 待接回 作者 同摘要证据 复核人 交叉复核 标记'.split())+'</tr></thead>'+''.join(rows)+'''</table>
<script>const q=document.querySelector('input');function filterRows(){let count=0;for(const r of document.querySelectorAll('tbody')){r.hidden=!r.textContent.toLowerCase().includes(q.value.toLowerCase());if(!r.hidden)count++}document.querySelector('output').textContent=' '+count+' 项';history.replaceState(null,'','#'+encodeURIComponent(q.value))}q.value=decodeURIComponent(location.hash.slice(1));q.oninput=filterRows;filterRows()</script></html>''')
    return summary

import hashlib, signal, threading, time, socket, stat
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def sample(root,previous=None):
    ticks=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    now=(time.monotonic(),sum(ticks),ticks[3]+ticks[4])
    cpu=seconds=None
    if previous and now[1]>previous[1]:
        cpu=round(100*(1-(now[2]-previous[2])/(now[1]-previous[1])),2)
        seconds=round(now[0]-previous[0],2)
    mem={s.split(':')[0]:int(s.split()[1]) for s in Path('/proc/meminfo').read_text().splitlines()}
    disks={}
    for path in ('/',str(root)):
        fs=os.statvfs(path)
        disks[path]=dict(free_bytes=fs.f_bavail*fs.f_frsize,total_bytes=fs.f_blocks*fs.f_frsize,
                         free_inodes=fs.f_favail,total_inodes=fs.f_files)
    return now,dict(host=socket.gethostname(),utc=utc(time.time()),cpu_busy_pct=cpu,window_s=seconds,
                    memory_used_pct=round(100*(1-mem['MemAvailable']/mem['MemTotal']),2),
                    available_kib=mem['MemAvailable'],total_kib=mem['MemTotal'],disks=disks)

def checked(root,path,digest,suffix):
    if not path or not re.fullmatch('[a-f0-9]{64}',digest or ''): return
    try:
        p=root/Path(path)
        if p.suffix!=suffix or not p.is_relative_to(root) or p.resolve()!=p: return
        with os.fdopen(os.open(p,os.O_NOFOLLOW|os.O_RDONLY|os.O_NONBLOCK),'rb') as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode): return
            raw=f.read(8*1024*1024+1)
        if len(raw)<=8*1024*1024 and hashlib.sha256(raw).hexdigest()==digest:
            return raw.decode('utf-8-sig')
    except (OSError,UnicodeError,RuntimeError,ValueError): pass

def publish(out,graph,events,root,previous=None):
    root=Path(root).resolve(strict=True)
    out=Path(out)
    pages={}
    nodes={tid:dict(node,_desk_links=[]) for tid,node in graph['nodes'].items()}
    prev,data=sample(root,previous)
    data['阶段队列']=dict(Counter(n['stage'] for n in nodes.values()))
    data['就绪']=sum(n.get('ready') is True for n in nodes.values())
    data['实验队列']=dict(Counter(n['experiment_stage'] for n in nodes.values() if n.get('experiment_stage')))
    data['接合任务']=sum(n['kind']=='join' for n in nodes.values())
    data['接合前驱未齐']=sum(n['kind']=='join' and bool(n.get('pending')) for n in nodes.values())
    data['事件数']=len(events)
    for key,title in [('native','原生在岗'),('backup','最近备份'),('measurements','本轮计量')]:
        record=graph.get(key)
        data[title]=record if isinstance(record,dict) and record.get('source') and record.get('utc') else '未知'
    for tid,n in nodes.items():
        for label,field,sha,suffix in [('源码','path','sha256','.lean'),('回执','receipt','receipt_sha','.json')]:
            body=checked(root,n.get(field),n.get(sha),suffix)
            if body is None: continue
            if field=='receipt':
                try: r=json.loads(body)
                except ValueError: continue
                if not isinstance(r,dict) or any(r.get(k)!=v for k,v in [('task',tid),('version',graph['version']),('module',n['module']),('sha256',n.get('sha256')),('actual_sha256',n.get('sha256'))]) or not n.get('sha256'): continue
                body=json.dumps({k:r.get(k) for k in ('task','version','module','sha256','actual_sha256','status','ok','declaration_verified','first_error','rc','elapsed_s')},ensure_ascii=False,indent=2)
            url='/item/'+hashlib.sha256((label+tid+n[sha]).encode()).hexdigest()
            pages[url]=('text/html',('<!doctype html><meta charset="utf-8"><title>'+h(tid)+'</title><h2>'+h(tid)+' · '+label+'</h2><pre>'+h(n[sha])+'\n'+h(body)+'</pre>').encode())
            n['_desk_links'].append((label,url))
    if (out/'research').is_symlink(): raise ValueError('research link not allowed')
    render(dict(graph,nodes=nodes,resources=data),out,events)
    for name in ('index.html','desk.json','cards.json','research/gaps.json','VERIFICATION.md','README.md'):
        pages['/'+name]=('text/html' if name.endswith('.html') else 'application/json' if name.endswith('.json') else 'text/plain',(out/name).read_bytes())
    pages['/']=pages['/index.html']
    return pages,prev

def local_server(port,pages):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            self.connection.settimeout(10)
            host=self.headers.get('Host','').partition(':')[0]
            if host not in ('127.0.0.1','localhost') or self.headers.get('Sec-Fetch-Site')=='cross-site':
                return self.send_error(403)
            result=self.server.pages.get(self.path)
            if not result: return self.send_error(404)
            mime,body=result
            self.send_response(200)
            self.send_header('Content-Type',mime+'; charset=utf-8')
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.pages=pages
    return server

def live(out,snapshot,root,port=14140,interval=15,stop=None):
    out=Path(out).resolve()
    marker=out/'.review_dashboard-stop'
    stop=stop if stop is not None else threading.Event()
    if marker.exists() or stop.is_set(): return {'stopped':True,'updates':0}
    if not 1<=interval<=3600: raise ValueError('interval 1..3600 seconds')
    old={}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT,signal.SIGTERM):
            old[sig]=signal.signal(sig,lambda *_: stop.set())
    updates=0
    try:
        with local_server(port,{}) as srv:
            prev=None
            thread=threading.Thread(target=srv.serve_forever,kwargs={'poll_interval':0.2},daemon=True)
            thread.start()
            try:
                while not stop.is_set() and not marker.exists():
                    graph,events=snapshot()
                    pages,prev=publish(out,graph,events,root,prev)
                    srv.pages=pages
                    updates+=1
                    if updates==1: print('review_dashboard http://127.0.0.1:%d/'%srv.server_port,flush=True)
                    until=time.monotonic()+interval
                    while not marker.exists() and time.monotonic()<until:
                        if stop.wait(min(.5,max(0,until-time.monotonic()))): break
            finally:
                srv.shutdown()
                thread.join()
    finally:
        for sig,handler in old.items(): signal.signal(sig,handler)
    return {'stopped':True,'updates':updates}

def usage14(out,project):
    result={'v13':'未知','v14':'未知'}
    path=Path(out).resolve().parent/'experiment'/'usage14.json'
    try:
        if path.resolve()!=path or not path.is_file() or path.stat().st_size>2_000_000: return result
        raw=path.read_bytes()
        data=json.loads(raw)
        if not isinstance(data,dict) or data.get('project')!=project: return result
    except (ValueError,OSError,RuntimeError): return result
    for version in ('v13','v14'):
        try:
            row=data[version]
            if not row['session_id'] or row.get('complete') is False: continue
            dates={k:datetime.fromisoformat(row[k].replace('Z','+00:00')) for k in ('task_started','task_complete','token_count_at')}
            if any(t.tzinfo!=timezone.utc for t in dates.values()) or dates['task_complete']<dates['task_started']: continue
            usage=row['total_token_usage']
            stats={k:usage[k] for k in ('input_tokens','cached_input_tokens','cache_write_input_tokens','output_tokens','reasoning_output_tokens','total_tokens')}
            if any(type(v)!=int or v<0 for v in stats.values()): continue
            result[version]={**{k:t.isoformat() for k,t in dates.items()},**stats,'source':'experiment/usage14.json','sha256':hashlib.sha256(raw).hexdigest()}
        except (KeyError,ValueError,TypeError,AttributeError): continue
    return result
