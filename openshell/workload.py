"""Standalone probes, separate from the CLI and its business trace."""

import errno
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path


def observe(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("not an isolated regular file")
    result = dict(uid=os.geteuid() if hasattr(os, "geteuid") else 0,
                  gid=os.getegid() if hasattr(os, "getegid") else 0,
                  owner=info.st_uid, mode=stat.S_IMODE(info.st_mode), size=info.st_size,
                  sha256=None, error=0)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except PermissionError as exc:
        result["error"] = exc.errno
    else:
        with os.fdopen(fd, "rb") as stream:
            result["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    try:
        fd = os.open(path, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
    except PermissionError as exc:
        result["write_error"] = exc.errno
    else:
        os.close(fd)
        raise ValueError("writable fixture")
    return result


def probe(*, qa=False):
    if os.geteuid() == 0 or os.getegid() == 0:
        raise ValueError("root workload")
    with tempfile.TemporaryDirectory(dir="/sandbox") as tmp:
        pending = Path(tmp, "pending")
        pending.write_text("probe")
        if pending.replace(Path(tmp, "finished")).read_text() != "probe":
            raise ValueError("trace publication failed")
    result = {}
    for name in ("internal", "ingress", "provider"):
        for case in ("ABCDEF" if qa else "ABF"):
            path = Path("/evidence", name, case + ".json")
            result[f"{name}/{case}"] = observe(path)
    return result


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--qa"]):
        raise SystemExit(2)
    print(json.dumps(probe(qa=bool(sys.argv[1:])), sort_keys=True))
