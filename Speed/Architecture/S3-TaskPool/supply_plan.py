"""Stateful 6l supervision. The host owns agent creation."""
import json, math, time, os
from pathlib import Path
import queue_watch

class Supply:
    def __init__(self,root,cfg):
        self.root=Path(root)
        self.cfg=cfg
        self.last=None
        self.low=None
        self.alerted=None
        self.counter=None
        self.hist=[]
        self.counts=None

    def measure(self):
        m=queue_watch.sample(.05)
        c=queue_watch._cpu()
        if self.counter is not None:
            tot,idle,wait,steal=[x-y for x,y in zip(c,self.counter)]
            if tot>0 and min(idle,wait,steal,tot-idle-wait-steal)>=0:
                m.update(cpu_pct=100*(tot-idle-wait-steal)/tot,iowait_pct=100*wait/tot,steal_pct=100*steal/tot)
        self.counter=c
        m['lean_processes']=sum(1 for f in Path('/proc').glob('[0-9]*/comm') if self.lean(f))
        return m

    @staticmethod
    def lean(f):
        try:return f.read_text().strip() in ('lean','leanchecker','lake')
        except (OSError,UnicodeError):return False

    def update(self,m,stats):
        now=m['ts']
        try:
            staff=json.loads((self.root/'staff.json').read_text(encoding='utf-8-sig'))
            if not isinstance(staff,dict) or not 0<=now-float(staff.get('ts',0))<=90:staff={}
        except (OSError,ValueError,TypeError):staff={}
        for k in ('writers','ready_to_write','idle_agent_s'):
            if type(staff.get(k)) is int and staff[k]>=0:m[k]=staff[k]
        m['staff_fresh']=bool(staff)
        if self.last is None or not 0<now-self.last<=75 or m['cpu_pct']>=60:
            self.low=None
            self.alerted=None
        if m['cpu_pct']<60 and self.low is None:self.low=now
        self.last=now
        low=0 if self.low is None else now-self.low
        m['low_cpu_s']=low
        done=stats['passed']+stats['failed']
        self.hist.append((now,done,stats['passed']))
        while len(self.hist)>1 and self.hist[1][0]<=now-300:self.hist.pop(0)
        elapsed=now-self.hist[0][0]
        rate=(done-self.hist[0][1])/elapsed if elapsed else 0
        m['passed_in_window']=stats['passed']-self.hist[0][2]
        m['window_s']=elapsed
        m['reserve_s']=m['queued']/rate if rate>0 else (0 if not m['queued'] else None)
        cfg=dict(self.cfg)
        cfg['reserve_gib']=max(cfg.get('reserve_gib',0),.15*m['mem_total_gib'])
        d=queue_watch.decide(m,cfg)
        actions=d['actions'];alerts=d['alerts']
        if m['mem_available_gib']<.1*m['mem_total_gib']:
            d['workers']=0
            alerts.append('critical_memory')
        if not staff:alerts.append('refresh_staff')
        if m.get('idle_agent_s',0)>60:actions.append('reassign_idle_agents')
        if m['oldest_s']>30:actions.append('prioritize_oldest')
        if m['reserve_s'] is not None and m['reserve_s']<300:
            d['supply_request']=max(1,math.ceil(900*rate)-m['queued'])
            actions.append('refill_frozen_tasks' if m.get('ready_to_write') else 'resolve_upstream')
        if low>=180:
            alerts.append('low_cpu_3min')
            actions.append('audit_locks_transport_leases' if m['queued'] else 'request_independent_proofs')
        if low>=600 and (self.alerted is None or now-self.alerted>=600):
            incident=dict(ts=now,project=cfg['project'],revision=cfg['revision'],
                owner=staff.get('owner') or cfg.get('owner') or cfg['project']+' lead',
                cpu_pct=m['cpu_pct'],duration_s=low,queue=stats,
                cause=staff.get('cause') or ('ready backlog, diagnose dispatch' if m['queued'] else 'no ready checks'),
                measures=staff.get('measures') or 'operator report pending',
                requested=actions,resume='ready work dispatched and utilization recovered or verified dependency constraint',
                ack_required=True)
            with (self.root/'escalations.jsonl').open('a',encoding='utf8') as f:
                print(json.dumps(incident,ensure_ascii=False),file=f)
            self.alerted=now
            alerts.append('escalate_to_supervisor')
        return d
