"""Private Linux service guard. No file creation, even on exhausted volumes."""
import os


def inspect(v):
    free = v.f_bavail * v.f_frsize
    nodes = v.f_favail if v.f_files else None
    blocked = (free < 64*1024**2 or (nodes is not None and nodes < 512)
               or bool(v.f_flag & getattr(os, "ST_RDONLY", 1)))
    low = (free < 1024**3 or (nodes is not None and nodes < max(4096, v.f_files*.01)))
    return dict(bytes_available=free, inodes_available=nodes,
                state="blocked" if blocked else "low" if low else "ok")


def check(paths):
    rows = {}
    for path in paths:
        try:
            rows[str(path)] = inspect(os.statvfs(path))
        except OSError as e:
            rows[str(path)] = dict(state="blocked", errno=e.errno)
    level = max((row["state"] for row in rows.values()), key=("ok","low","blocked").index)
    return dict(state=level, paths=rows)
