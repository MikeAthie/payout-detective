"""Test-only process entry. Keep the real server and readers in a single child."""

import json
import os
import sys
from pathlib import Path

from payout_detective.adapters import tools, trace


def main():
    mode = sys.argv.pop(1)
    path = Path(sys.argv[-1])
    root = Path(json.loads(path.read_bytes())["fixture_root"])
    sentinel = path.with_name("write-attempt")

    def audit(event, args):
        if event != "open" or not isinstance(args[0], str):
            return
        if args[2] & (os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_RDWR | os.O_APPEND):
            if Path(args[0]).resolve().is_relative_to(root):
                sentinel.touch()
                raise PermissionError("synthetic data is read-only")

    sys.addaudithook(audit)
    if mode in {"H1", "commit-failure", "commit-delay"}:
        publish = trace.TraceWriter._publish

        def fault(writer, record):
            if record.status == "ok":
                if mode == "H1" and record.sequence == 2:
                    # Abrupt exit after the reader returns, before publishing the result.
                    os._exit(86)
                if record.sequence == 1 and mode.startswith("commit-"):
                    path.with_name("mapping-state").write_text(
                        str(writer.provider_payment_id is None), encoding="utf-8"
                    )
                    if mode == "commit-failure":
                        raise OSError("test publication failure")
                    import time
                    time.sleep(0.05)
            return publish(writer, record)

        trace.TraceWriter._publish = fault
    return tools.main()


if __name__ == "__main__":
    raise SystemExit(main())
