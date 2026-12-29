"""Minimal NeroLean dispatcher.

The code deliberately delegates proof ownership to the existing V15.1 native
worker and writer protocol. The only new orchestration is a bounded pipeline
lane runner, so the default path has no V18 strategy layer or extra ledger.
"""
import json,sys
from pathlib import Path


def _client(argv):
    import batch_worker
    return batch_worker.main(argv)


def _writer(argv):
    import writer_api
    return writer_api.main(argv)


def main(argv):
    if not argv:
        print("usage: auto.py --lite worker|writer|lane ...", file=sys.stderr)
        return 2
    mode=argv[0]
    if mode == "worker":
        if len(argv) < 2:
            return 2
        return _client(argv[1:])
    if mode == "writer":
        return _writer(argv[1:])
    if mode == "lane":
        import lite_lane
        return lite_lane.main(argv[1:])
    if mode == "status":
        if len(argv) != 2:
            return 2
        return _writer([argv[1], "status"])
    if mode == "serve":
        if len(argv) != 2:
            return 2
        return _writer([argv[1], "serve"])
    if mode == "once":
        if len(argv) != 2:
            return 2
        return _writer([argv[1], "once"])
    if mode == "stop":
        if len(argv) != 3:
            return 2
        return _writer([argv[1], "stop", argv[2]])
    print(json.dumps({"error":"unknown lite action"}, ensure_ascii=False), file=sys.stderr)
    return 2

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
