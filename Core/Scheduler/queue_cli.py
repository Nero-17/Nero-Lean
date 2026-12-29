"""Private V7 integration for auto.py."""
import json
import signal
import sys
from cluster import require, read

def options(group):
    from queue_service import options as add
    add(None,group)

def run(args, s, decide, host):
    from queue_service import Service, validate
    from task_graph import plan
    def admitted(spec):
        return validate(spec,decide(spec))
    decision = decide(s)
    c = s["v7"]
    if args.plan7 or not any((args.serve7,args.drain7,args.status7,args.pipe7,
                              args.launch7,args.submit7,args.receipt7)):
        if decision["action"] != "ready":
            print(json.dumps(decision))
            return 2 if args.plan7 else 0
        decision["v7"] = plan(c) if c.get("tasks") else {"mode":"site"}
        decision["execute"] = False
        print(json.dumps(decision,ensure_ascii=False))
        return 0
    host()
    service = Service(args.review, admitted)
    if args.pipe7:
        for raw in sys.stdin:
            try:
                result = service.request(json.loads(raw))
            except Exception as exc:
                result = {"error":str(exc)}
            print(json.dumps(result),flush=True)
        return 0
    if args.submit7:
        result = service.request({"submit":read(args.submit7)})
    elif args.receipt7:
        result = service.request({"receipt":args.receipt7})
    elif args.status7:
        result = service.request({"status":True})
    else:
        if args.launch7:
            from dataflow import compile_jobs
            require(c.get("tasks"), "missing frozen task graph")
            service.request({"submit":compile_jobs(c,plan(c))})
        for sig in (signal.SIGTERM,signal.SIGINT):
            signal.signal(sig,lambda *_:service.stop.set())
        result = service.serve(drain=not args.serve7)
    print(json.dumps(result,ensure_ascii=False))
    if (args.launch7 or args.drain7) and any(result.get(k) for k in ("blocked","failed","queued","running")):
        return 1
    return 0
