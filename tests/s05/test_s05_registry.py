"""Check receipt searches through the real registry and private commit trace."""

from pathlib import Path

import pytest

from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.tools import dispatch
from payout_detective.adapters.trace import FileEvidenceTrace, TraceWriter
from payout_detective.domain.model import ReaderManifest

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
RECEIPTS = "find_webhook_receipts"
HISTORY = "get_provider_history"


def registry(tmp_path, revision):
    scope = demo_scope("run_s05", revision=revision)
    manifest = ReaderManifest(scope=scope, fixture_root=FIXTURES, trace_dir=tmp_path)
    return manifest, TraceWriter(scope, tmp_path)


@pytest.mark.parametrize("order", [(HISTORY, RECEIPTS), (RECEIPTS, HISTORY)])
def test_s05_01_u1_is_independent_of_receipt_search(tmp_path, order):
    manifest, writer = registry(tmp_path, "B")
    scope = manifest.scope
    assert writer.provider_payment_id is None
    internal = dispatch(manifest, writer, "get_payout", {"payout_id": "po_1042"})
    payment = internal.records[0].provider_payment_id
    assert payment == writer.provider_payment_id == "pid_7K2M"

    results = {
        tool: dispatch(manifest, writer, tool, {"provider_payment_id": payment})
        for tool in order
    }
    history = results[HISTORY]
    assert (history.query_ref, history.outcome, history.records) == ("U1", "unavailable", ())
    ingress = results[RECEIPTS]
    assert (ingress.query_ref, ingress.outcome, ingress.queried_id) == ("WQ1", "ok", payment)
    assert ingress.coverage.completeness == "complete"
    assert [(row.ref, row.receipt_id) for row in ingress.records] == [("W1", "rc_1")]

    calls = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert tuple(call.tool for call in calls) == ("get_payout", *order)
    assert tuple(call.result for call in calls) == (internal, *results.values())


def test_s05_01_guess_before_mapping_cannot_publish_receipts(tmp_path):
    manifest, writer = registry(tmp_path, "B")
    scope = manifest.scope
    with pytest.raises(ValueError):
        dispatch(manifest, writer, RECEIPTS, {"provider_payment_id": "pid_7K2M"})
    assert writer.provider_payment_id is None
    (call,) = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    assert call.tool == RECEIPTS
    assert call.status == "error"
    assert call.result is None


@pytest.mark.parametrize(
    ("revision", "end", "completeness", "refs"),
    [
        ("A", "10:00", "complete", ["W1"]),
        ("C", "08:45", "complete", ["W1"]),
        ("D", "08:59", "partial", ["W1"]),
        ("E", "10:00", "complete", ["W1", "W2"]),
        ("F", "10:00", "complete", ["W1"]),
    ],
)
def test_s05_shared_ingress_follows_mapping_and_cutoff(tmp_path, revision, end, completeness, refs):
    manifest, writer = registry(tmp_path, revision)
    internal = dispatch(manifest, writer, "get_payout", {"payout_id": "po_1042"})
    payment = internal.records[0].provider_payment_id
    assert (payment != "pid_7K2M") == (revision == "F")
    result = dispatch(manifest, writer, RECEIPTS, {"provider_payment_id": payment})
    assert result.queried_id == payment
    assert result.coverage.covered[1].isoformat() == f"2026-12-16T{end}:00+00:00"
    assert result.coverage.completeness == completeness
    assert [row.ref for row in result.records] == refs
