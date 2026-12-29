"""Optional local JSONL bridge. Requires an approved CLI, account and data boundary."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def decode(raw):
    events = [json.loads(x) for x in raw.splitlines() if x.strip()]
    if not events or events[-1]["type"] != "turn.completed":
        raise ValueError("model turn incomplete")
    items = [x["item"] for x in events if x["type"]=="item.completed"]
    if any(x["type"] not in ("agent_message","reasoning","error") for x in items):
        raise ValueError("unexpected tool activity")
    answers = [x["text"] for x in items if x["type"]=="agent_message"]
    if not answers:
        raise ValueError("no answer")
    return dict(answer=answers[-1].strip(), usage=events[-1].get("usage"))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli",type=Path)
    parser.add_argument("--model")
    parser.add_argument("--timeout",type=int,default=150)
    args=parser.parse_args()
    if not args.cli.is_absolute() or not args.cli.is_file():
        parser.error("use an absolute executable path")
    cmd=[str(args.cli),"exec","--skip-git-repo-check","--ephemeral","--sandbox","read-only","--json"]
    if args.model:
        cmd.extend(["--model",args.model])
    for line in sys.stdin.buffer:
        req=json.loads(line)
        r=subprocess.run(cmd+["-"],input=req["prompt"].encode(),capture_output=True,
                         timeout=args.timeout,check=True)
        print(json.dumps(decode(r.stdout)),flush=True)


if __name__=="__main__":
    main()
