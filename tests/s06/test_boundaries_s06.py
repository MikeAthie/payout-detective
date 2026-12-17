"""Check S06 with real lookup envelopes and the analyst's CLI."""

import json
from pathlib import Path

import pytest

from payout_detective.adapters.contracts import demo_scope, parse_json
from payout_detective.adapters.tools import dispatch
from payout_detective.adapters.trace import FileEvidenceTrace, TraceWriter
from payout_detective.application.admission import admit
from payout_detective.domain.model import (
    ReaderManifest,
    Rejection,
    TurnReceipt,
    UnknownCoverage,
)

ROOT = Path(__file__).resolve().parents[2] / "fixtures"


def gather(manifest):
    writer = TraceWriter(manifest.scope, manifest.trace_dir)
    lookup = dispatch(manifest, writer, "get_payout", {"payout_id": "po_1042"})
    args = {"provider_payment_id": lookup.records[0].provider_payment_id}
    dispatch(manifest, writer, "get_provider_history", args)
    dispatch(manifest, writer, "find_webhook_receipts", args)


@pytest.mark.parametrize("unsafe", ["W1:log", "W1\n"])
def test_04_case_e_unsafe_citation_preserves_report(
    unsafe, monkeypatch, capsys, tmp_path
):
    from payout_detective.cli import main

    monkeypatch.setenv("PAYOUT_DETECTIVE_FIXTURE_ROOT", str(ROOT))
    monkeypatch.setenv("PAYOUT_DETECTIVE_REVISION", "E")
    monkeypatch.setenv("PAYOUT_DETECTIVE_DIAGNOSTICS", "1")
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    explanations = []

    class Runner:
        def __init__(self, *, manifest):
            self.manifest = parse_json(ReaderManifest, manifest.read_bytes())

        def gather(self, payout_id, session):
            gather(self.manifest)
            # Fault injection touches only the temporary trace after publication.
            path = self.manifest.trace_dir / "000003.json"
            call = json.loads(path.read_bytes())
            (row,) = (r for r in call["result"]["records"] if r["ref"] == "W1")
            row["ref"] = unsafe
            path.write_text(json.dumps(call), encoding="utf-8")
            return TurnReceipt(
                run_id=session.run_id,
                process_ok=True,
                envelope_ok=True,
                acknowledgment="DONE",
            )

        def explain(self, plan, session):
            explanations.append(plan)
            return Rejection(reason_code="invalid_plan")

    code = main(["po_1042"], runner_factory=Runner)
    out, err = capsys.readouterr()
    assert code == 3, (code, err)
    assert "No financial verdict" in out and "manual review" in out
    assert unsafe not in out and "Report output failed" not in err
    result = json.loads(err.split("PD_RESULT ")[1])
    assert result["gathering"] == "invalid" and result["assessment"] is None
    assert result["route"]["rule_id"] == "R02" and not explanations
    assert all(unsafe not in call["refs"] for call in result["safe_call_summary"])


@pytest.fixture
def unavailable(request, tmp_path, monkeypatch, done):
    """Generate outages with the actual S04 and S05 handlers."""
    source = request.param
    revision = "B" if source == "provider" else "A"
    scope = demo_scope(done.run_id, revision)
    if source == "ingress":
        original = Path.read_bytes

        def unavailable_log(path):
            data = original(path)
            if path == ROOT / "ingress" / "A.json":
                log = json.loads(data)
                log.update(available=False, intervals=[], records=[])
                return json.dumps(log).encode()
            return data

        monkeypatch.setattr(Path, "read_bytes", unavailable_log)

    gather(ReaderManifest(scope=scope, trace_dir=tmp_path, fixture_root=ROOT))
    calls = FileEvidenceTrace(scope, tmp_path).seal(scope.run_id)
    index = 1 if source == "provider" else 2
    response = calls[index].result
    assert response.outcome == "unavailable" and response.records == ()
    assert response.reason_code == f"{source}_unavailable"
    assert response.query_ref == ("U1" if source == "provider" else "WQ1")
    assert isinstance(response.coverage, UnknownCoverage)
    assert admit(scope, calls, done).gathering == "complete"
    return scope, calls, index


@pytest.mark.parametrize("unavailable", ["provider", "ingress"], indirect=True)
@pytest.mark.parametrize(
    "fault",
    [
        "complete",
        "partial",
        "wrong_reason",
        "foreign_reason",
        "event_reference",
        "reference_collision",
        "forged_missing",
    ],
)
def test_03_outage_invariants(unavailable, answers, done, fault):
    scope, calls, index = unavailable
    coverage = answers[index].coverage
    changes = {
        "complete": {"coverage": coverage},
        "partial": {
            "coverage": coverage.model_copy(
                update={
                    "completeness": "partial",
                    "covered": (scope.start, scope.start),
                }
            )
        },
        "wrong_reason": {"reason_code": "provider_not_found"},
        "foreign_reason": {"reason_code": "internal_unavailable"},
        "event_reference": {"query_ref": "P3" if index == 1 else "W1"},
        "reference_collision": {"query_ref": "L1"},
        "forged_missing": {"outcome": "not_found"},
    }[fault]
    bad = calls[index].result.model_copy(update=changes)
    changed = list(calls)
    changed[index] = calls[index].model_copy(update={"result": bad})
    outcome = admit(scope, tuple(changed), done)
    assert outcome.gathering == "invalid" and outcome.evidence is None


def test_03_missing_object_is_distinct_from_an_outage(scope, calls, done):
    provider = calls[1].result.model_copy(
        update={
            "outcome": "not_found",
            "records": (),
            "reason_code": "provider_not_found",
            "coverage": UnknownCoverage(kind="unknown"),
        }
    )
    altered = (calls[0], calls[1].model_copy(update={"result": provider}), calls[2])
    assert admit(scope, altered, done).gathering == "complete"
    wrong = provider.model_copy(update={"query_ref": "U1"})
    altered = (calls[0], calls[1].model_copy(update={"result": wrong}), calls[2])
    assert admit(scope, altered, done).gathering == "invalid"


@pytest.mark.parametrize("field", ["query_ref", "reason_code", "coverage"])
def test_03_internal_outage_matches_s03(scope, calls, done, field):
    original = calls[0].result
    internal = original.model_copy(
        update={
            "outcome": "unavailable",
            "records": (),
            "reason_code": "internal_unavailable",
            "coverage": UnknownCoverage(kind="unknown"),
        }
    )
    forged = {
        "query_ref": "U1",
        "reason_code": "provider_unavailable",
        "coverage": original.coverage,
    }
    bad = internal.model_copy(update={field: forged[field]})
    altered = (calls[0].model_copy(update={"result": bad}),)
    assert admit(scope, altered, done).gathering == "invalid"


@pytest.mark.parametrize("index", [0, 1, 2])
def test_03_successful_search_cannot_claim_outage_reference(scope, calls, done, index):
    changed = list(calls)
    result = calls[index].result.model_copy(update={"query_ref": "U1"})
    changed[index] = calls[index].model_copy(update={"result": result})
    assert admit(scope, tuple(changed), done).gathering == "invalid"


def test_03_ingress_not_found_is_not_a_search(scope, calls, done):
    result = calls[2].result.model_copy(
        update={
            "outcome": "not_found",
            "reason_code": "ingress_not_found",
            "coverage": UnknownCoverage(kind="unknown"),
            "records": (),
        }
    )
    altered = (*calls[:2], calls[2].model_copy(update={"result": result}))
    assert admit(scope, altered, done).gathering == "invalid"
