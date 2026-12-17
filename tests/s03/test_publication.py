"""S03 publication checks through the real registry and S06 writer."""

import json
import os
from pathlib import Path

import pytest

from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.provider import get_provider_history
from payout_detective.adapters.receipts import find_webhook_receipts
from payout_detective.adapters.tools import dispatch
from payout_detective.adapters.trace import (
    FileEvidenceTrace,
    TraceWriteError,
    TraceWriter,
)
from payout_detective.application.admission import admit
from payout_detective.domain.model import ReaderManifest, TurnReceipt

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
PAYOUT = {"payout_id": "po_1042"}
DEPENDENTS = ("get_provider_history", "find_webhook_receipts")


def registry(tmp_path, revision="A", root=FIXTURES):
    scope = demo_scope("s03-publication", revision=revision)
    manifest = ReaderManifest(
        scope=scope, fixture_root=root, trace_dir=tmp_path / "trace"
    )
    manifest.trace_dir.mkdir()
    writer = TraceWriter(scope, manifest.trace_dir)

    def call(tool, arguments):
        return dispatch(manifest, writer, tool, arguments)

    return manifest, writer, call


def assert_readers_blocked(manifest, writer, guessed_id):
    # A real open on this path would fail with FileNotFoundError instead.
    for read in (get_provider_history, find_webhook_receipts):
        with pytest.raises(ValueError) as exc:
            read(
                guessed_id,
                mapped_id=writer.provider_payment_id,
                scope=manifest.scope,
                path=manifest.trace_dir / "absent.json",
            )
        assert guessed_id not in str(exc.value)


@pytest.mark.parametrize("interrupt", [False, True])
def test_rotated_id_requires_committed_l1(tmp_path, monkeypatch, interrupt):
    manifest, writer, call = registry(tmp_path, "F")

    # Only the internal fixture supplies the correct guess for the negative probe.
    internal = json.loads((FIXTURES / "internal" / "F.json").read_bytes())
    fresh = internal["records"][0]["provider_payment_id"]
    assert fresh != "pid_7K2M"
    assert writer.provider_payment_id is None

    original_replace = os.replace
    pending = []

    def check_before_commit(src, dst):
        target = Path(dst)
        if (
            target.parent == manifest.trace_dir
            and target.suffix == ".json"
            and target.exists()
        ):
            assert writer.provider_payment_id is None
            assert_readers_blocked(manifest, writer, fresh)
            pending.append(json.loads(target.read_bytes()))
            if interrupt:
                raise OSError("synthetic interrupted L1 publication")
        return original_replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", check_before_commit)
        if interrupt:
            with pytest.raises(TraceWriteError):
                call("get_payout", PAYOUT)
        else:
            lookup = call("get_payout", PAYOUT)

    assert len(pending) == 1
    assert pending[0]["status"] == "pending"
    assert "pid_" not in json.dumps(pending)
    trace = FileEvidenceTrace(manifest.scope, manifest.trace_dir)
    if interrupt:
        assert writer.provider_payment_id is None
        assert_readers_blocked(manifest, writer, fresh)
        for tool in DEPENDENTS:
            with pytest.raises(TraceWriteError):
                call(tool, {"provider_payment_id": fresh})
        (unfinished,) = trace.seal(manifest.scope.run_id)
        assert unfinished.status == "pending"
        assert unfinished.result is None
        assert fresh not in unfinished.model_dump_json()
        return

    assert writer.provider_payment_id == lookup.records[0].provider_payment_id == fresh
    assert_readers_blocked(manifest, writer, "pid_7K2M")
    for tool in DEPENDENTS:
        result = call(tool, {"provider_payment_id": fresh})
        assert result.outcome == "ok"
        assert result.queried_id == fresh
    calls = trace.seal(manifest.scope.run_id)
    assert [record.tool for record in calls] == ["get_payout", *DEPENDENTS]
    assert calls[0].result == lookup
    for row in calls[1:]:
        assert json.loads(row.arguments_json) == {"provider_payment_id": fresh}


@pytest.mark.parametrize(
    "case", ["not_found", "unassigned", "ambiguous", "unavailable"]
)
def test_unresolved_lookup_never_grants_access(tmp_path, case):
    source = json.loads((FIXTURES / "internal" / "A.json").read_bytes())
    if case == "unassigned":
        source["records"][0]["provider_payment_id"] = None
    elif case == "ambiguous":
        source["records"].append(
            {
                **source["records"][0],
                "ref": "L2",
                "attempt_id": "a_2",
                "provider_payment_id": "pid_other",
            }
        )
    else:
        source.update(records=[], available=case != "unavailable")
    (tmp_path / "internal").mkdir()
    (tmp_path / "internal" / "A.json").write_text(json.dumps(source), encoding="utf-8")
    manifest, writer, call = registry(tmp_path, root=tmp_path)
    result = call("get_payout", PAYOUT)
    assert result.outcome == ("not_found" if case == "unassigned" else case)
    assert result.records == ()
    assert "pid_" not in result.model_dump_json()
    assert writer.provider_payment_id is None
    for tool in DEPENDENTS:
        with pytest.raises(ValueError):
            call(tool, {"provider_payment_id": "pid_7K2M"})
    first, *rejected = FileEvidenceTrace(manifest.scope, manifest.trace_dir).seal(
        manifest.scope.run_id
    )
    assert first.result == result
    assert "pid_" not in first.model_dump_json()
    assert len(rejected) == 2
    assert all(row.status == "error" and row.result is None for row in rejected)


@pytest.mark.parametrize(
    "arguments", [{"payout_id": "po_other"}, {**PAYOUT, "as_of": "later"}]
)
def test_registry_rejects_bad_scope_before_open(tmp_path, arguments):
    manifest, writer, call = registry(tmp_path, root=tmp_path)
    with pytest.raises(ValueError) as exc:
        call("get_payout", arguments)
    assert "pid_" not in str(exc.value)
    assert writer.provider_payment_id is None
    (rejected,) = FileEvidenceTrace(manifest.scope, manifest.trace_dir).seal(
        manifest.scope.run_id
    )
    assert rejected.status == "error"
    assert rejected.result is None
    assert "pid_" not in rejected.model_dump_json()


def test_unassigned_payout_stops_cleanly_at_one_committed_lookup(tmp_path):
    source = json.loads((FIXTURES / "internal" / "A.json").read_bytes())
    source["records"].append(
        {
            **source["records"][0],
            "ref": "L2",
            "provider_payment_id": None,
            "updated_at": "2026-12-16T10:00:00Z",
            "observed_at": "2026-12-16T10:00:00Z",
        }
    )
    (tmp_path / "internal").mkdir()
    (tmp_path / "internal" / "A.json").write_text(json.dumps(source), encoding="utf-8")
    manifest, writer, call = registry(tmp_path, root=tmp_path)
    assert call("get_payout", PAYOUT).outcome == "not_found"
    assert writer.provider_payment_id is None
    scope = manifest.scope
    calls = FileEvidenceTrace(scope, manifest.trace_dir).seal(scope.run_id)
    assert len(calls) == 1
    assert "pid_" not in calls[0].model_dump_json()
    turn = TurnReceipt(
        run_id=scope.run_id, process_ok=True, envelope_ok=True, acknowledgment="DONE"
    )
    result = admit(scope, calls, turn)
    assert result.gathering == "identity_unresolved"
    assert result.evidence is None
    assert "pid_" not in result.model_dump_json()
