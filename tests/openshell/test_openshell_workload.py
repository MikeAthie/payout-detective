"""Independent probes and non-live acceptance checks."""

import errno
import hashlib
import os
import runpy
from pathlib import Path

import pytest

OS = Path(__file__).resolve().parents[2] / "openshell"


def script(name="qualify"):
    return runpy.run_path(str(OS / f"{name}.py"))


def test_workload_tries_open_without_writing(tmp_path, monkeypatch):
    path = tmp_path / "A.json"
    path.write_bytes(b"synthetic")
    calls = []
    real = os.open

    def attempt(file, flags, *args, **kwargs):
        calls.append(flags)
        if flags & os.O_WRONLY:
            raise PermissionError(errno.EACCES, "denied")
        return real(file, flags, *args, **kwargs)

    observe = script("workload")["observe"]
    monkeypatch.setattr(os, "open", attempt)
    row = observe(path)
    assert row["sha256"] == hashlib.sha256(b"synthetic").hexdigest()
    assert row["error"] == 0 and row["write_error"] == errno.EACCES
    assert len(calls) == 2 and not any(f & os.O_TRUNC for f in calls)
    assert path.read_bytes() == b"synthetic"


def test_workload_rejects_writable_or_missing(tmp_path):
    observe = script("workload")["observe"]
    path = tmp_path / "A.json"
    with pytest.raises(FileNotFoundError):
        observe(path)
    path.write_bytes(b"synthetic")
    with pytest.raises(ValueError, match="writable"):
        observe(path)
    assert path.read_bytes() == b"synthetic"


def test_reader_guard_selection():
    guard = script("reader_guard")["is_reader"]
    assert guard(["python", "-m", "payout_detective.adapters.tools", "--manifest", "/file"])
    assert guard(["python", "/app/.venv/bin/payout-detective-mcp", "--manifest", "/file"])
    assert not guard(["python", "/app/.venv/bin/payout-detective", "po_1042"])


def denied():
    return {
        "gathering": "incomplete", "assessment": None, "explanation": None,
        "explanation_status": "skipped", "route": {"rule_id": "R02"},
        "exit_code": 3,
        "safe_call_summary": [
            {"tool": "get_payout", "queried_id": "po_1042", "error_code": None, "refs": ["L1"]},
            {"tool": "get_provider_history", "queried_id": "pid_7K2M", "error_code": "EACCES", "refs": []},
        ],
    }


def test_denial_is_not_outage_or_reader_crash():
    check = script()["check_outcome"]
    good = denied()
    check("denied", good, 3)
    failed = good["safe_call_summary"][1]
    for bad in ({"assessment": {}}, {"explanation": {}}, {"explanation_status": "accepted"},
                {"exit_code": 0}, {"route": {"rule_id": "R04"}}, {"safe_call_summary": []},
                {"safe_call_summary": [failed]}, {"gathering": "complete"}):
        with pytest.raises(ValueError):
            check("denied", {**good, **bad}, 3)
    for change in [{"queried_id": "wrong"}, {"error_code": None}, {"refs": ["U1"]}, {"refs": ["P3"]}]:
        bad = denied()
        bad["safe_call_summary"][1].update(change)
        with pytest.raises(ValueError):
            check("denied", bad, 3)
    with pytest.raises(ValueError):
        check("B", good, 3)


@pytest.mark.parametrize("failure", [None, KeyboardInterrupt, RuntimeError])
def test_cleanup_on_exit_or_interruption(failure):
    disposable = script()["disposable"]
    commands = []

    def run(*argv):
        commands.append(argv)
        if "list" in argv:
            return "[]"
        return ""

    try:
        with disposable(run, "pd-isolated", "pd:one", "policy.yaml"):
            if failure:
                raise failure
    except (KeyboardInterrupt, RuntimeError):
        if not failure:
            raise
    assert commands[0][:2] == ("sandbox", "create")
    assert "--no-auto-providers" in commands[0]
    assert ("sandbox", "delete", "pd-isolated") in commands
    assert commands[-1][:2] == ("sandbox", "list")
