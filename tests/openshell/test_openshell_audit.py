"""The hook is installed by a .pth file, which Python can evaluate twice."""

import runpy
import sys
from pathlib import Path

import pytest

OS = Path(__file__).resolve().parents[2] / "openshell"


def test_reader_guard_activates_once(monkeypatch):
    activate = runpy.run_path(str(OS/"reader_guard.py"))["activate"]
    seen = []
    monkeypatch.setattr(sys, "orig_argv", ["python", "-m", "payout_detective.adapters.tools"])
    for key in ("confine", "watch_provider"):
        monkeypatch.setitem(activate.__globals__, key, lambda k=key: seen.append(k))
    activate()
    activate()
    assert seen == ["confine", "watch_provider"]


def test_require_real_open_bound_to_run():
    check = runpy.run_path(str(OS/"qualify.py"))["check_open"]
    row = dict(run_id="fresh", error=13, cli_pid=2, node_pid=3, mcp_pid=4, revision="A")
    check(row, "fresh", "A", True)
    for changed in (dict(error=0), dict(error=1), dict(run_id="old"), dict(revision="B"),
                    dict(node_pid=0), dict(cli_pid=4)):
        with pytest.raises(ValueError):
            check({**row, **changed}, "fresh", "A", True)


def test_linux_proc_argv_uses_nul_terminators():
    is_cli = runpy.run_path(str(OS/"reader_guard.py"))["is_cli"]
    argv = bytes([0]).join([b"python", b"/app/.venv/bin/payout-detective", b"po_1042", b""])
    assert is_cli(argv)
    assert not is_cli(b"python\\0/app/.venv/bin/payout-detective\\0po_1042")
