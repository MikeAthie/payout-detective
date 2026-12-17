"""Exercise real reader, admission and routing boundaries with synthetic lookups."""

from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from payout_detective.adapters.contracts import IngressFixture, demo_scope, parse_json
from payout_detective.adapters.tools import dispatch
from payout_detective.adapters.trace import FileEvidenceTrace, TraceWriter
from payout_detective.application.admission import admit
from payout_detective.domain.financial import evaluate
from payout_detective.domain.model import ReaderManifest, TurnReceipt
from payout_detective.domain.routing import route

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture
def workspace(tmp_path):
    with TemporaryDirectory(dir=tmp_path) as private:
        yield Path(private)


def move_w2(root, p3, offset, with_id, include_later):
    """Change only the private copy of E ingress. S05 still performs the actual search."""
    log = parse_json(IngressFixture, (FIXTURES / "ingress" / "E.json").read_bytes())
    w1, w2 = log.records
    assert w2.ref == "W2" and w2.event_id == p3.event_id
    when = p3.occurred_at + timedelta(minutes=offset)
    moved = w2.model_copy(
        update={
            "received_at": when,
            "observed_at": when,
            "event_id": p3.event_id if with_id else None,
        }
    )
    rows = (w1, moved)
    if include_later:
        rows += (w2.model_copy(update={"ref": "W3", "receipt_id": "rc_3"}),)
    path = root / "ingress" / "E.json"
    path.parent.mkdir()
    path.write_text(
        log.model_copy(update={"records": rows}).model_dump_json(), encoding="utf-8"
    )


def assess(workspace, offset=None, with_id=True, *, include_later=False, revision="E"):
    scope = demo_scope("s07_chronology", revision)
    manifest = ReaderManifest(
        scope=scope, fixture_root=FIXTURES, trace_dir=workspace / "trace"
    )
    writer = TraceWriter(scope, manifest.trace_dir)
    internal = dispatch(manifest, writer, "get_payout", {"payout_id": scope.payout_id})
    args = {"provider_payment_id": internal.records[0].provider_payment_id}
    provider = dispatch(manifest, writer, "get_provider_history", args)
    if offset is not None:
        p3 = next(event for event in provider.records if event.ref == "P3")
        move_w2(workspace, p3, offset, with_id, include_later)
        manifest = manifest.model_copy(update={"fixture_root": workspace})
    dispatch(manifest, writer, "find_webhook_receipts", args)
    calls = FileEvidenceTrace(scope, manifest.trace_dir).seal(scope.run_id)
    turn = TurnReceipt(
        run_id=scope.run_id, process_ok=True, envelope_ok=True, acknowledgment="DONE"
    )
    admitted = admit(scope, calls, turn)
    assert admitted.gathering == "complete", admitted.diagnostics
    assessment = evaluate(admitted.evidence, scope.rules_version)
    receipt = next(f for f in assessment.findings if f.id == "return_receipt")
    decision = route("complete", assessment, scope.policy_version)
    return receipt, decision.checks[-1].id, tuple(t.ref for t in assessment.timeline)


@pytest.mark.parametrize(
    "revision,rule,refs,check",
    [
        ("A", "F08", ("P3", "WQ1"), "compare_delivery"),
        ("B", "F09", ("U1", "WQ1"), "recheck_provider"),
        ("C", "F09", ("P2", "WQ1"), "recheck_provider"),
        ("D", "F09", ("P3", "WQ1"), "inspect_coverage"),
        ("E", "F07", ("W2",), "trace_processing"),
        ("F", "F08", ("P3", "WQ1"), "compare_delivery"),
    ],
)
def test_s07_01_admitted_reads_and_routing(workspace, revision, rule, refs, check):
    receipt, actual_check, timeline = assess(workspace, revision=revision)
    assert (receipt.rule_id, receipt.refs, actual_check) == (rule, refs, check)
    assert ("P3" in timeline) == (revision not in ("B", "C"))


@pytest.mark.parametrize("with_id", [True, False])
def test_s07_04_0840_is_before_the_0900_return(workspace, with_id):
    receipt, check, timeline = assess(workspace, -20, with_id)
    assert timeline[-3:] == ("P2", "W2", "P3")
    assert (receipt.rule_id, receipt.value, check) == (
        "F09",
        "unverified",
        "inspect_coverage",
    )
    assert receipt.reason_code == "inconsistent_chronology"
    assert receipt.refs == ("P3", "W2", "WQ1")


@pytest.mark.parametrize("with_id", [True, False])
@pytest.mark.parametrize("offset", [0, 1])
def test_s07_04_receipt_at_or_after_return_is_positive(workspace, with_id, offset):
    receipt, check, _ = assess(workspace, offset, with_id)
    assert (receipt.rule_id, receipt.refs, check) == (
        "F07",
        ("W2",),
        "trace_processing",
    )


@pytest.mark.parametrize("with_id", [True, False])
def test_s07_04_later_receipt_wins_without_citing_the_early_one(workspace, with_id):
    receipt, check, timeline = assess(workspace, -20, with_id, include_later=True)
    assert timeline[-3:] == ("W2", "P3", "W3")
    assert (receipt.rule_id, receipt.refs, check) == (
        "F07",
        ("W3",),
        "trace_processing",
    )
