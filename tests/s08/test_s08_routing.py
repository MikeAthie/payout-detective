"""S08 operational handoffs from gathering status and frozen financial findings."""

from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from payout_detective.adapters.contracts import demo_scope
from payout_detective.domain import routing
from payout_detective.domain.model import (
    AcceptedPlan,
    Check,
    ExplanationInput,
    ExplanationPlan,
    FinancialAssessment,
    Finding,
    GatherResult,
    IngressCoverage,
    InvestigationResult,
    Rejection,
    RunRequest,
    Session,
    TimelineEntry,
    TurnReceipt,
    UnknownCoverage,
)
from payout_detective.domain.routing import route


def _finding(name, rule, value, reason, *refs):
    return Finding(id=name, value=value, rule_id=rule, reason_code=reason, refs=refs)


RETURNED = _finding("provider_outcome", "F04", "returned", "payment_returned", "P3")
CONFIRMED = _finding("status_mismatch", "F06", "confirmed", "returned_and_completed", "P3", "L1")
GAP = _finding("return_receipt", "F08", "no_match_in_window", "complete_search", "P3", "WQ1")
PARTIAL = _finding("return_receipt", "F09", "unverified", "incomplete_coverage", "P3", "WQ1")
RECORDED = _finding("return_receipt", "F07", "recorded", "matching_receipt", "W2")


def _assessment(*, provider=RETURNED, mismatch=CONFIRMED, receipt=GAP):
    # Keep scope fixed. Only findings should choose the route.
    return FinancialAssessment(
        scope=demo_scope("test-s08"),
        rules_version="1",
        timeline=(),
        ingress_coverage=UnknownCoverage(kind="unknown"),
        findings=(
            _finding("internal_status", "F01", "completed", "internal_view", "L1"),
            provider,
            mismatch,
            receipt,
            _finding("beneficiary_credit", "F10", "unverified", "outside_scope"),
            _finding("merchant_recredit", "F10", "unverified", "outside_scope"),
        ),
    )


@pytest.mark.parametrize(
    ("gathering", "rule", "check"),
    [
        ("identity_unresolved", "R01", "clarify_attempt"),
        ("incomplete", "R02", "manual_review"),  # Includes a denied provider read.
        ("invalid", "R02", "manual_review"),
    ],
)
def test_s08_01_stop_before_assessment(gathering, rule, check):
    decision = route(gathering, None, "1")

    assert decision.policy_version == "1"
    assert decision.rule_id == rule
    assert decision.disposition == "keep_open"
    assert decision.primary == "Support"
    assert decision.supporting is None
    assert [(c.id, c.team) for c in decision.checks] == [(check, "Support")]


@pytest.mark.parametrize(
    ("status", "reason", "rule", "exit_code"),
    [
        ("identity_unresolved", "not_found", "R01", 2),
        ("identity_unresolved", "ambiguous", "R01", 2),
        ("incomplete", "EACCES", "R02", 3),
        ("invalid", "invalid_trace", "R02", 3),
    ],
)
def test_s08_01_coordinator_skips_explanation(tmp_path, status, reason, rule, exit_code):
    from payout_detective.application.run import InvestigatePayout

    scope = demo_scope("test-s08")

    def session(name):
        return Session(
            run_id=scope.run_id, workspace=tmp_path / name,
            config=tmp_path / f"{name}.json", deadline=60.0,
        )

    request = RunRequest(
        scope=scope, gather_session=session("gather"), explain_session=session("explain"),
    )
    runner, trace = Mock(), Mock()
    runner.gather.return_value = TurnReceipt(
        run_id=scope.run_id, process_ok=True, envelope_ok=True, acknowledgment="DONE",
    )
    trace.seal.return_value = ()
    admitted = GatherResult(gathering=status, diagnostics=(reason,))
    service = InvestigatePayout(runner, trace, admit=Mock(return_value=admitted))

    result = service.run(request)

    assert result.route.rule_id == rule
    assert result.exit_code == exit_code
    assert result.assessment is None
    assert result.explanation_status == "skipped"
    assert reason in result.diagnostics
    runner.explain.assert_not_called()


@pytest.mark.parametrize("gathering", [None, "unknown", "complete"])
def test_no_handoff_for_missing_or_invalid_inputs(gathering):
    with pytest.raises(ValueError):
        route(gathering, None, "1")


@pytest.mark.parametrize("gathering", ["identity_unresolved", "incomplete", "invalid"])
def test_unknown_policy_cannot_even_issue_a_support_route(gathering):
    with pytest.raises(ValueError):
        route(gathering, None, "2")


@pytest.mark.parametrize("gathering", ["identity_unresolved", "incomplete", "invalid", "unknown"])
def test_reject_assessment_without_complete_gathering(gathering):
    with pytest.raises(ValueError):
        route(gathering, _assessment(), "1")


def test_no_fallback_for_unknown_policy_with_complete_assessment():
    with pytest.raises(ValueError):
        route("complete", _assessment(), "2")


def test_reject_unknown_policy_pinned_to_assessment():
    assessment = _assessment()
    scope = assessment.scope.model_copy(update={"policy_version": "other"})
    with pytest.raises(ValueError):
        route("complete", assessment.model_copy(update={"scope": scope}), "1")


@pytest.mark.parametrize(
    ("receipt", "final_check"),
    [
        pytest.param(GAP, "compare_delivery", id="A"),
        pytest.param(PARTIAL, "inspect_coverage", id="D"),
        pytest.param(RECORDED, "trace_processing", id="E"),
    ],
)
def test_s08_02_mismatch_assigns_ordered_checks(receipt, final_check):
    decision = route("complete", _assessment(receipt=receipt), "1")

    assert decision.policy_version == "1"
    assert decision.rule_id == "R03"
    assert decision.disposition == "keep_open"
    assert decision.primary == "Payments Operations"
    assert decision.supporting == "Engineering"
    assert [(c.id, c.team) for c in decision.checks] == [
        ("verify_return", "Payments Operations"),
        ("verify_recredit", "Payments Operations"),
        (final_check, "Engineering"),
    ]


@pytest.mark.parametrize(
    ("rule", "value"),
    [("F07", "unverified"), ("F08", "recorded"), ("F09", "absent"), ("F99", "recorded")],
)
def test_impossible_receipt_cannot_issue_an_engineering_check(rule, value):
    receipt = _finding("return_receipt", rule, value, "inconsistent", "WQ1")
    with pytest.raises(ValueError):
        route("complete", _assessment(receipt=receipt), "1")


OUTAGE = _finding("provider_outcome", "F05", "unverified", "unavailable", "U1")
FAILED = _finding("provider_outcome", "F03", "failed", "failed", "P2")
SENT = _finding("provider_outcome", "F02", "sent", "payout_completed", "P1")


def _no_mismatch(provider, receipt=None):
    mismatch = _finding(
        "status_mismatch", "F06", "unestablished", "mismatch_unestablished", *provider.refs, "L1"
    )
    if receipt is None:
        receipt = _finding(
            "return_receipt", "F09", "unverified", "no_confirmed_return", *provider.refs, "WQ1"
        )
    return _assessment(provider=provider, mismatch=mismatch, receipt=receipt)


@pytest.mark.parametrize(
    ("provider", "receipt"),
    [
        pytest.param(OUTAGE, None, id="B-explicit-outage"),
        pytest.param(OUTAGE, RECORDED, id="provider-outage-with-W2"),
        pytest.param(FAILED, None, id="C-latest-failure"),
    ],
)
def test_s08_03_recheck_provider(provider, receipt):
    decision = route("complete", _no_mismatch(provider, receipt), "1")

    assert decision.policy_version == "1"
    assert decision.rule_id == "R04"
    assert decision.disposition == "keep_open"
    assert decision.primary == "Payments Operations"
    assert decision.supporting is None
    assert [(c.id, c.team) for c in decision.checks] == [
        ("recheck_provider", "Payments Operations")
    ]


@pytest.mark.parametrize(
    ("reason", "refs"),
    [
        pytest.param("indeterminate_latest", ("PQ1", "P2", "P3"), id="conflict"),
        pytest.param("indeterminate_latest", ("PQ1",), id="empty-history"),
        pytest.param("not_found", ("PQ1",), id="missing"),
        pytest.param("incomplete_history", ("PQ1", "P3"), id="partial"),
        pytest.param("unsupported_status", ("PQ1", "P3"), id="unknown-status"),
    ],
)
def test_s08_03_other_f05_reasons_need_support_review(reason, refs):
    provider = _finding("provider_outcome", "F05", "unverified", reason, *refs)
    decision = route("complete", _no_mismatch(provider), "1")

    assert decision.policy_version == "1"
    assert decision.rule_id == "R05"
    assert decision.disposition == "keep_open"
    assert decision.primary == "Support"
    assert decision.supporting is None
    assert [(c.id, c.team) for c in decision.checks] == [("review_evidence", "Support")]


def test_s08_03_webhook_outage_alone_is_not_a_provider_outage():
    outage = _finding("return_receipt", "F09", "unverified", "unavailable", "P1", "WQ1")
    assert route("complete", _no_mismatch(SENT, outage), "1").rule_id == "R05"


def test_s08_03_return_alone_does_not_establish_mismatch():
    assessment = _no_mismatch(RETURNED, GAP)
    pending = _finding("internal_status", "F01", "pending", "internal_view", "L1")
    assessment = assessment.model_copy(update={"findings": (pending, *assessment.findings[1:])})
    assert route("complete", assessment, "1").rule_id == "R05"


def test_s08_03_malformed_routing_findings_cannot_default_to_review():
    bad_mismatch = CONFIRMED.model_copy(update={"rule_id": "F01"})
    with pytest.raises(ValueError):
        route("complete", _assessment(mismatch=bad_mismatch), "1")
    bad_provider = OUTAGE.model_copy(update={"rule_id": "F03"})
    with pytest.raises(ValueError):
        route("complete", _no_mismatch(bad_provider), "1")


def test_s08_03_invalid_assessment_cannot_default_to_review():
    assessment = _assessment()
    with pytest.raises(ValueError):
        route("complete", assessment.model_copy(update={"findings": ()}), "1")
    with pytest.raises(ValueError):
        duplicate = assessment.model_copy(update={"findings": (*assessment.findings, OUTAGE)})
        route("complete", duplicate, "1")


@pytest.fixture
def case_a():
    baseline = _assessment()
    scope = baseline.scope
    window = (scope.start, scope.as_of)
    coverage = IngressCoverage(
        kind="interval", completeness="complete", requested=window, covered=window,
        account=scope.account, destination=scope.destination, family=scope.family,
    )

    def event(source, ref, day, hour, minute, second, status, detail=None):
        return TimelineEntry(
            source=source, ref=ref, at=datetime(2026, 12, day, hour, minute, second, tzinfo=UTC),
            status=status, statusDetails=detail,
        )

    timeline = (
        event("provider", "P1", 14, 10, 0, 0, "payout_completed"),
        event("ingress", "W1", 14, 10, 0, 2, "payout_completed"),
        event("internal", "L1", 14, 10, 0, 3, "completed"),
        event("provider", "P2", 16, 8, 30, 0, "failed"),
        event("provider", "P3", 16, 9, 0, 0, "cancelled", "payment_returned"),
    )
    return baseline.model_copy(update={"timeline": timeline, "ingress_coverage": coverage})


def test_s08_04_reassign_operations_without_changing_any_evidence(case_a, monkeypatch):
    before = case_a.model_dump_json().encode()
    original = route("complete", case_a, "1")
    assert original.rule_id == "R03"  # The superseded failure does not trigger R04.
    assert original.primary == "Payments Operations"
    assert case_a.model_dump_json().encode() == before

    monkeypatch.setattr(routing, "_OPERATIONS", "Returns Desk")
    changed = route("complete", case_a, "1")

    assert changed.rule_id == original.rule_id
    assert changed.primary == "Returns Desk"
    assert changed.supporting == "Engineering"
    assert [(c.id, c.team) for c in changed.checks] == [
        ("verify_return", "Returns Desk"),
        ("verify_recredit", "Returns Desk"),
        ("compare_delivery", "Engineering"),
    ]
    assert case_a.model_dump_json().encode() == before


def test_s08_04_handoff_depends_only_on_findings(case_a):
    stripped = _assessment()
    stripped = stripped.model_copy(
        update={
            "scope": demo_scope("another-run", revision="F"),
            "findings": tuple(reversed(stripped.findings)),
        }
    )
    assert route("complete", stripped, "1") == route("complete", case_a, "1")


def test_s08_05_frozen_handoff_blocks_in_place_changes(case_a):
    decision = route("complete", case_a, "1")
    before = decision.model_dump_json()
    with pytest.raises(ValidationError):
        decision.checks[0].team = "Override"
    with pytest.raises(ValidationError):
        decision.checks += (Check(id="resend", team="Override"),)
    with pytest.raises(ValidationError):
        decision.checks = decision.checks[1:]
    assert decision.model_dump_json() == before


LINKS = (
    ("verify_return", "provider_outcome", ("P3",)),
    ("verify_recredit", "merchant_recredit", ()),
    ("compare_delivery", "return_receipt", ("P3", "WQ1")),
)


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"owner": "Override"}, id="reassign"),
        pytest.param({"links": (*LINKS, ("resend", "provider_outcome", ("P3",)))}, id="add"),
        pytest.param({"links": LINKS[:-1]}, id="drop"),
    ],
)
def test_s08_05_rejected_plan_preserves_rendered_handoff(case_a, change):
    from payout_detective.application.plan import validate_plan
    from payout_detective.cli import render

    decision = route("complete", case_a, "1")
    before = decision.model_dump_json()
    context = ExplanationInput(
        turn_token="test-s08",
        assessment=case_a,
        route=decision,
        reference_index=("L1", "P1", "P2", "P3", "W1", "WQ1"),
    )
    plan = ExplanationPlan(
        turn_token=context.turn_token, emphasis=(), hypothesis="none", links=LINKS,
    )
    assert isinstance(validate_plan(plan, context), AcceptedPlan)
    # Simulate an untrusted adapter bypassing the wire schema.
    rejection = validate_plan(plan.model_copy(update=change), context)
    assert isinstance(rejection, Rejection)
    assert context.route.model_dump_json() == before

    result = InvestigationResult(
        run_id=case_a.scope.run_id,
        scope=case_a.scope,
        gathering="complete",
        assessment=case_a,
        route=context.route,
        explanation_status="rejected",
        diagnostics=(rejection.reason_code,),
        exit_code=4,
    )
    report = render(result)
    assert "Keep the ticket open (R03)" in report
    assert [line for line in report.splitlines() if line.partition(". ")[0].isdigit()] == [
        "1. Payments Operations - Verify the return.",
        "2. Payments Operations - Verify merchant re-credit.",
        "3. Engineering - Compare delivery attempts with ingress.",
    ]
    assert "Override" not in report
    assert result.route.model_dump_json() == before
