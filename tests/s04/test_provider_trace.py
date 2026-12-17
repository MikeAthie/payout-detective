"""S04 joins the registry and S06's real trace without preloading a provider file."""

import errno
import json
from pathlib import Path

import pytest

from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.tools import dispatch
from payout_detective.adapters.trace import FileEvidenceTrace, TraceWriter
from payout_detective.application.admission import admit
from payout_detective.domain.model import ReaderManifest, TurnReceipt

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
HISTORY = "get_provider_history"


def registry(tmp_path, revision="A"):
    scope = demo_scope(f"s04-{revision}", revision)
    manifest = ReaderManifest(
        scope=scope, fixture_root=FIXTURES, trace_dir=tmp_path / "trace"
    )
    return manifest, TraceWriter(scope, manifest.trace_dir)


def resolve(manifest, writer):
    internal = dispatch(manifest, writer, "get_payout", {"payout_id": "po_1042"})
    payment = internal.records[0].provider_payment_id
    assert payment == writer.provider_payment_id
    return payment


def seal(manifest):
    return FileEvidenceTrace(manifest.scope, manifest.trace_dir).seal(
        manifest.scope.run_id
    )


def admit_calls(manifest, calls):
    turn = TurnReceipt(
        run_id=manifest.scope.run_id,
        process_ok=True,
        envelope_ok=True,
        acknowledgment="DONE",
    )
    return admit(manifest.scope, calls, turn)


@pytest.mark.parametrize("commit_first", [False, True])
def test_s04_04_unbound_requests_never_open_provider(
    tmp_path, monkeypatch, commit_first
):
    original = Path.open

    def guard(path, *args, **kwargs):
        if path.parent == FIXTURES / "provider":
            pytest.fail("unbound request reached provider history")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    manifest, writer = registry(tmp_path)
    assert writer.provider_payment_id is None
    if commit_first:
        assert resolve(manifest, writer) == "pid_7K2M"
    supplied = "pid_other" if commit_first else "pid_7K2M"
    with pytest.raises(ValueError):
        dispatch(manifest, writer, HISTORY, {"provider_payment_id": supplied})

    call = seal(manifest)[-1]
    assert call.status == "error"
    assert call.result is None


@pytest.mark.parametrize(
    ("revision", "query", "refs"),
    [
        ("A", "PQ1", ("P1", "P2", "P3")),
        ("F", "PQ1", ("P1", "P2", "P3")),
        ("B", "U1", ()),
    ],
)
def test_s04_03_provider_reads_once_after_mapping(
    tmp_path, monkeypatch, revision, query, refs
):
    original = Path.open
    opened = []

    def observe(path, *args, **kwargs):
        if path.parent == FIXTURES / "provider":
            opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", observe)
    manifest, writer = registry(tmp_path, revision)
    payment = resolve(manifest, writer)
    assert not opened
    if revision == "F":
        assert payment != "pid_7K2M"

    args = {"provider_payment_id": payment}
    result = dispatch(manifest, writer, HISTORY, args)
    assert opened == [FIXTURES / "provider" / f"{revision}.json"]
    assert (result.queried_id, result.query_ref) == (payment, query)
    assert tuple(row.ref for row in result.records) == refs
    assert all(row.payment_id == payment for row in result.records)
    dispatch(manifest, writer, "find_webhook_receipts", args)
    assert len(opened) == 1
    calls = seal(manifest)
    first, second, _ = calls
    assert (first.tool, first.status) == ("get_payout", "ok")
    assert (second.tool, second.status, second.result) == (HISTORY, "ok", result)
    assert json.loads(second.arguments_json) == args

    admitted = admit_calls(manifest, calls)
    assert admitted.gathering == "complete"
    assert admitted.evidence.provider == result
    assert admitted.evidence.ingress.query_ref == "WQ1"


def test_s04_03_denial_reaches_s06_without_u1(tmp_path, monkeypatch):
    manifest, writer = registry(tmp_path)
    payment = resolve(manifest, writer)
    original = Path.open

    def deny_provider(path, *args, **kwargs):
        if path == FIXTURES / "provider" / "A.json":
            raise PermissionError(errno.EACCES, "denied", str(path))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_provider)
    args = {"provider_payment_id": payment}
    with pytest.raises(PermissionError) as error:
        dispatch(manifest, writer, HISTORY, args)

    assert error.value.errno == errno.EACCES
    calls = seal(manifest)
    first, denied = calls
    assert first.status == "ok"
    assert json.loads(denied.arguments_json) == args
    assert (denied.tool, denied.status, denied.error_code) == (
        HISTORY,
        "error",
        "EACCES",
    )
    assert denied.result is None
    assert str(FIXTURES) not in denied.model_dump_json()

    admitted = admit_calls(manifest, calls)
    assert admitted.gathering == "incomplete"
    assert admitted.evidence is None
    assert "EACCES" in admitted.diagnostics
    safe = admitted.safe_call_summary[-1]
    assert safe.queried_id == payment
    assert safe.error_code == "EACCES"
    assert safe.refs == ()
