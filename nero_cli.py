"""NeroLean. Read-only plans by default. All actions run on authorized GCE."""
import argparse
import json
import os
import runpy
import sys
from pathlib import Path
import bootstrap
import workflow
import auto

def emit(data):
    print(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2))

def main(args):
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_subparsers(dest='action',required=True)
    for action in ('plan','packet','pool'):
        p=group.add_parser(action)
        p.add_argument('plan',type=Path)
        if action=='packet':
            p.add_argument('ids',nargs='+')
        if action=='pool':
            p.add_argument('root',type=Path)
            p.add_argument('operation')
    group.add_parser('modules')
    group.add_parser('diagnose')
    adapters={'batch':'repair_worker','lanes':'batch_lanes','pipeline':'lite','workload':'auto',
              'cluster':'cluster','join':'join','audit':'audit','compare':'cost','native':'native_ledger',
              'writer':'writer_api','review':'review_api','compact':'context_worker','strategy':'strategy_worker'}
    if args and args[0] in adapters:
        auto.host()
        name=adapters[args[0]]
        sys.argv=[name]+args[1:]
        os.environ['PYTHONPATH']=os.pathsep.join(str(bootstrap.ROOT/k) for k in bootstrap.MODULES)
        if name=='auto':
            return auto.main()
        if name=='native_ledger':
            import native_ledger
            return native_ledger.main(args[1:],strict=13)
        if name in ('lite','review_api','writer_api','context_worker','repair_worker','strategy_worker','batch_lanes'):
            import importlib
            return importlib.import_module(name).main(args[1:])
        runpy.run_module(name,run_name='__main__')
        return
    parser.epilog='Project adapters: '+', '.join(adapters)
    opt=parser.parse_args(args)
    if opt.action=='modules':
        return emit(bootstrap.MODULES)
    if opt.action=='diagnose':
        import classification
        report=json.load(sys.stdin)
        kind=classification.classify(report)
        return emit(dict(kind=kind,repair=kind=='math',first_error=report.get('first_error','')[:800]))
    if opt.action=='pool': auto.host()
    if opt.action=='pool' and opt.operation in ('status','stop'):
        return emit(workflow.execute({},opt.root,opt.operation,json.loads(sys.stdin.read() or '{}')))
    plan=json.loads(opt.plan.read_bytes())
    if opt.action=='plan':
        return emit(dict(plan_sha256=workflow.fingerprint(plan),**workflow.prepare(plan)))
    if opt.action=='packet':
        return emit(workflow.packets(plan,opt.ids))
    result=workflow.execute(plan,opt.root,opt.operation,json.load(sys.stdin))
    emit(result)
    if opt.operation=='verify' and (not result or not all(r['passed'] for r in result)):
        return 2

if __name__=='__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError,KeyError,OSError,TypeError,RuntimeError) as exc:
        sys.exit(str(exc))
