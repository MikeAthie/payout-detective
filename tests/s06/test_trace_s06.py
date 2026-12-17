"""S06-01 / S06-03. Real filesystem and process failures at the trace boundary."""

import errno
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from payout_detective.adapters.trace import (
    FileEvidenceTrace,
    TraceError,
    TraceWriteError,
    TraceWriter,
)

INTERNAL = "get_payout"
PROVIDER = "get_provider_history"
INGRESS = "find_webhook_receipts"
PAYOUT = {"payout_id": "po_1042"}
MAPPED = {"provider_payment_id": "pid_rotated"}


def test_pending_before_read_and_only_committed_mapping(tmp_path, scope, answers):
    directory = tmp_path / "trace"
    writer = TraceWriter(scope, directory)
    host = FileEvidenceTrace(scope, directory)

    def read():
        assert writer.provider_payment_id is None
        (path,) = directory.glob("*.json")
        entry = json.loads(path.read_bytes())
        assert entry["status"] == "pending"
        assert entry["result"] is None
        assert json.loads(entry["arguments_json"]) == PAYOUT
        if os.name == "posix":
            assert directory.stat().st_mode & 0o077 == path.stat().st_mode & 0o077 == 0
        return answers[0]

    result = writer.execute(INTERNAL, PAYOUT, read)
    assert writer.provider_payment_id == "pid_rotated"
    (record,) = host.seal(scope.run_id)
    assert record.status == "ok"
    assert record.result == result == answers[0]
    assert record.started_at <= record.retrieved_at
    assert record.sequence == 1
    assert record.run_id == scope.run_id
    assert record.scope_id == scope.scope_id
    assert record.fixture_revision == "A"


def test_serializes_calls_through_commit(tmp_path, scope, answers):
    writer = TraceWriter(scope, tmp_path)
    entered, release, waiting, dependent = Event(), Event(), Event(), Event()

    def first():
        entered.set()
        assert release.wait(5)
        return answers[0]

    def read():
        dependent.set()
        assert writer.provider_payment_id == "pid_rotated"
        return answers[1]

    def second():
        waiting.set()
        return writer.execute(PROVIDER, MAPPED, read)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(writer.execute, INTERNAL, PAYOUT, first)
        assert entered.wait(5)
        two = pool.submit(second)
        assert waiting.wait(5)
        try:
            assert not dependent.wait(0.1)
        finally:
            release.set()
        assert one.result() == answers[0]
        assert two.result() == answers[1]
    a, b = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert a.retrieved_at <= b.started_at
    assert a.call_id != b.call_id


def test_first_write_failure_exits_process_without_read(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.touch()
    program = """
from pathlib import Path
import sys
from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.trace import TraceWriter
writer = TraceWriter(demo_scope("child"), Path(sys.argv[1]))
try:
    writer.execute("get_payout", {"payout_id": "po_1042"}, lambda: print("read"))
except Exception:
    print("caught")
"""
    proc = subprocess.run(
        [sys.executable, "-B", "-c", program, str(blocked)],
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode != 0 and proc.stdout == b"" and proc.stderr == b""


def test_interrupt_replacing_pending_blocks_both_reads(
    monkeypatch, tmp_path, scope, answers
):
    writer = TraceWriter(scope, tmp_path)
    replace = os.replace

    def interrupt(src, dst):
        if Path(dst).exists():
            assert json.loads(Path(dst).read_bytes())["status"] == "pending"
            assert json.loads(Path(src).read_bytes())["status"] == "ok"
            assert writer.provider_payment_id is None
            raise OSError("interrupted")
        return replace(src, dst)

    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(TraceWriteError):
        writer.execute(INTERNAL, PAYOUT, lambda: answers[0])
    assert writer.provider_payment_id is None
    for tool in (PROVIDER, INGRESS):
        with pytest.raises(TraceWriteError):
            writer.execute(tool, MAPPED, lambda: pytest.fail("dependent read"))
    (record,) = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert record.status == "pending" and record.result is None


def test_only_one_business_child_even_after_restart(tmp_path, scope, answers):
    first = TraceWriter(scope, tmp_path)
    second = TraceWriter(scope, tmp_path)
    assert list(tmp_path.iterdir()) == []
    first.execute(INTERNAL, PAYOUT, lambda: answers[0])
    with pytest.raises(TraceWriteError):
        second.execute(PROVIDER, MAPPED, lambda: pytest.fail("second writer read"))
    with pytest.raises(TraceError):
        FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)


@pytest.mark.parametrize(
    "damage",
    [
        "extra",
        "directory",
        "rename",
        "malformed",
        "duplicate_key",
        "sequence",
        "scope_id",
        "fixture_revision",
        "run_id",
        "call_id",
        "replay",
        "host_run",
    ],
)
def test_seal_rejects_corruption(tmp_path, scope, answers, damage):
    writer = TraceWriter(scope, tmp_path)
    writer.execute(INTERNAL, PAYOUT, lambda: answers[0])
    writer.execute(PROVIDER, MAPPED, lambda: answers[1])
    first, path = sorted(tmp_path.glob("*.json"))
    if damage == "extra":
        (tmp_path / "notes.tmp").touch()
    elif damage == "directory":
        (tmp_path / "directory").mkdir()
    elif damage == "rename":
        path.rename(tmp_path / "other.json")
    elif damage == "malformed":
        path.write_bytes(b"{")
    elif damage == "duplicate_key":
        path.write_bytes(b'{"sequence":2,' + path.read_bytes()[1:])
    elif damage == "replay":
        first.unlink()
    elif damage != "host_run":
        data = json.loads(path.read_bytes())
        data[damage] = {
            "sequence": 4,
            "call_id": json.loads(first.read_bytes())["call_id"],
        }.get(damage, "wrong")
        path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(TraceError):
        FileEvidenceTrace(scope, tmp_path).seal(
            "other" if damage == "host_run" else scope.run_id
        )


@pytest.mark.parametrize(
    "error, code",
    [
        (PermissionError(errno.EACCES, "private/path"), "EACCES"),
        (FileNotFoundError(errno.ENOENT, "private/path"), "ENOENT"),
        (RuntimeError("private/path"), "read_failed"),
    ],
)
def test_failed_read_preserves_only_safe_code(tmp_path, scope, answers, error, code):
    writer = TraceWriter(scope, tmp_path)
    writer.execute(INTERNAL, PAYOUT, lambda: answers[0])

    def fail():
        raise error

    with pytest.raises(type(error)):
        writer.execute(PROVIDER, MAPPED, fail)
    _, call = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert call.status == "error" and call.error_code == code and call.result is None
    assert json.loads(call.arguments_json) == MAPPED
    assert "private" not in call.model_dump_json()


@pytest.mark.parametrize(
    "tool, arguments",
    [
        (PROVIDER, MAPPED),
        (INGRESS, MAPPED),
        (INTERNAL, {"payout_id": "other"}),
        (INTERNAL, {**PAYOUT, "cutoff": "tomorrow"}),
    ],
)
def test_unauthorized_request_is_traced_before_rejection(
    tmp_path, scope, tool, arguments
):
    writer = TraceWriter(scope, tmp_path)
    with pytest.raises(ValueError):
        writer.execute(tool, arguments, lambda: pytest.fail("unbound read"))
    (record,) = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert record.status == "error" and record.result is None
    assert record.tool == tool and json.loads(record.arguments_json) == arguments
    assert writer.provider_payment_id is None


@pytest.mark.parametrize("field", ["queried_id", "attempt_id", "as_of", "source"])
def test_bad_mapping_never_released(tmp_path, scope, answers, field):
    writer = TraceWriter(scope, tmp_path)
    result = answers[0]
    if field == "attempt_id":
        row = result.records[0].model_copy(update={field: "other"})
        result = result.model_copy(update={"records": (row,)})
    elif field == "source":
        result = answers[1]
    else:
        result = result.model_copy(
            update={field: scope.start if field == "as_of" else "wrong"}
        )
    with pytest.raises(ValueError):
        writer.execute(INTERNAL, PAYOUT, lambda: result)
    assert writer.provider_payment_id is None
    (record,) = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert record.error_code == "invalid_result" and record.result is None


def test_replay_with_other_bound_account(tmp_path, scope, answers):
    writer = TraceWriter(scope, tmp_path)
    writer.execute(INTERNAL, PAYOUT, lambda: answers[0])
    changed = scope.model_copy(update={"account": "other"})
    with pytest.raises(TraceError):
        FileEvidenceTrace(changed, tmp_path).seal(scope.run_id)


@pytest.mark.parametrize(
    "tool, arguments", [(INTERNAL, PAYOUT), (PROVIDER, MAPPED), (INGRESS, MAPPED)]
)
def test_repeated_lookup_traced_without_second_read(
    scope, tmp_path, answers, tool, arguments
):
    writer = TraceWriter(scope, tmp_path)
    writer.execute(INTERNAL, PAYOUT, lambda: answers[0])
    if tool != INTERNAL:
        writer.execute(tool, arguments, lambda: answers[1 if tool == PROVIDER else 2])
    with pytest.raises(ValueError):
        writer.execute(tool, arguments, lambda: pytest.fail("re-read"))
    records = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert records[-1].status == "error" and records[-1].tool == tool


def test_03_killed_provider_leaves_only_pending(tmp_path, scope, done):
    from payout_detective.application.admission import admit

    program = """
import os
import sys
from pathlib import Path
from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.payout import get_payout
from payout_detective.adapters.trace import TraceWriter
scope = demo_scope("run_s06")
writer = TraceWriter(scope, Path(sys.argv[1]))
def internal():
    return get_payout(scope.payout_id, scope=scope, path=Path("fixtures/internal/A.json"))
writer.execute("get_payout", {"payout_id": scope.payout_id}, internal)
arguments = {"provider_payment_id": writer.provider_payment_id}
writer.execute("get_provider_history", arguments, lambda: os._exit(73))
"""
    child = subprocess.run(
        [sys.executable, "-B", "-c", program, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        timeout=15,
    )
    assert child.returncode == 73
    records = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert [row.status for row in records] == ["ok", "pending"]
    result = admit(scope, records, done)
    assert result.gathering == "incomplete" and result.evidence is None
    assert "U1" not in result.model_dump_json()


@pytest.mark.parametrize(
    "scenario, expected",
    [
        ("outage", "complete"),
        ("denied", "incomplete"),
        ("missing", "incomplete"),
        ("bad_schema", "invalid"),
    ],
)
def test_03_real_registry_proof(scenario, expected, scope, tmp_path, monkeypatch, done):
    from payout_detective.adapters.tools import dispatch
    from payout_detective.application.admission import admit
    from payout_detective.domain.model import ReaderManifest

    revision = "B" if scenario == "outage" else "A"
    scope = scope.model_copy(update={"fixture_revision": revision})
    root = Path(__file__).resolve().parents[2] / "fixtures"
    manifest = ReaderManifest(scope=scope, fixture_root=root, trace_dir=tmp_path)
    writer = TraceWriter(scope, tmp_path)
    opened = []
    original = Path.read_bytes

    def observe(path):
        if path.parent == root / "provider":
            opened.append(path.name)
            if scenario == "denied":
                raise PermissionError(errno.EACCES, "synthetic denial", str(path))
            if scenario == "missing":
                raise FileNotFoundError(errno.ENOENT, "missing", str(path))
            if scenario == "bad_schema":
                return b"{}"
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", observe)
    internal = dispatch(manifest, writer, INTERNAL, PAYOUT)
    args = {"provider_payment_id": internal.records[0].provider_payment_id}
    assert opened == []
    if scenario == "outage":
        outage = dispatch(manifest, writer, PROVIDER, args)
        assert outage.outcome == "unavailable" and outage.query_ref == "U1"
    else:
        with pytest.raises((ValueError, OSError)):
            dispatch(manifest, writer, PROVIDER, args)
    assert opened == [f"{revision}.json"]
    dispatch(manifest, writer, INGRESS, args)
    sealed = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    result = admit(scope, sealed, done)
    assert result.gathering == expected
    assert str(root) not in result.model_dump_json()
    if scenario == "outage":
        assert result.evidence.provider == outage
        assert result.evidence.ingress.query_ref == "WQ1"
        assert result.evidence.ingress.records[0].ref == "W1"
    else:
        assert result.evidence is None and sealed[1].result is None
        assert "U1" not in result.model_dump_json()
        if scenario in ("denied", "missing"):
            call = result.safe_call_summary[1]
            assert call.queried_id == args["provider_payment_id"] and not call.refs
            assert call.error_code == ("EACCES" if scenario == "denied" else "ENOENT")


def test_seal_compares_exact_file_names(tmp_path, scope, answers):
    writer = TraceWriter(scope, tmp_path)
    writer.execute(INTERNAL, PAYOUT, lambda: answers[0])
    (path,) = tmp_path.glob("*.json")
    path.rename(tmp_path / "rename")
    (tmp_path / "rename").rename(path.with_suffix(".JSON"))
    with pytest.raises(TraceError):
        FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)


def test_interrupted_first_rename_never_enters_reader(
    tmp_path, scope, done, monkeypatch
):
    from payout_detective.application.admission import admit

    def interrupt(src, dst):
        raise OSError("before pending rename")

    writer = TraceWriter(scope, tmp_path)
    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(TraceWriteError):
        writer.execute(INTERNAL, PAYOUT, lambda: pytest.fail("unrecorded read"))
    host = FileEvidenceTrace(scope, tmp_path)
    sealed = host.seal(scope.run_id)
    assert len(sealed) == 1 and sealed[0].status == "pending"
    assert sealed[0].result is None
    outcome = admit(scope, sealed, done)
    assert outcome.gathering == "incomplete" and outcome.evidence is None
    # Once sealed, the host never consults the directory again.
    (tmp_path / "extra").touch()
    assert host.seal(scope.run_id) is sealed
