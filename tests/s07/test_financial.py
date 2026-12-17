"""Handwritten S07 observations and expectations, independent of reader fixtures."""

import json
from datetime import UTC, datetime, timedelta
from itertools import permutations

import pytest
from pydantic import ValidationError

from payout_detective.domain.financial import evaluate
from payout_detective.domain.model import (
    AttemptRef,
    CallRecord,
    CaseScope,
    EvidenceSet,
    IngressCoverage,
    IntervalCoverage,
    LookupResult,
    PayoutView,
    PointCoverage,
    ProviderEvent,
    TurnReceipt,
    UnknownCoverage,
    WebhookReceipt,
)

START = datetime(2026, 12, 14, 10, tzinfo=UTC)
END = datetime(2026, 12, 16, 10, tzinfo=UTC)
FAILED = datetime(2026, 12, 16, 8, 30, tzinfo=UTC)
RETURNED = datetime(2026, 12, 16, 9, tzinfo=UTC)
PAYMENT = "pid_7K2M"
L1 = PayoutView(
    ref="L1",
    payment_id="po_1042",
    attempt_id="a_1",
    provider_payment_id=PAYMENT,
    status="completed",
    updated_at=START + timedelta(seconds=3),
    observed_at=START + timedelta(seconds=3),
)


def event(n, status, when, detail=None, sequence=None):
    return ProviderEvent(
        ref=f"P{n}",
        event_id=f"ev_{n}",
        payment_id=PAYMENT,
        status=status,
        statusDetails=detail,
        occurred_at=when,
        observed_at=when or END,
        sequence=sequence,
    )


P1 = event(1, "payout_completed", START)
P2 = event(2, "failed", FAILED)
P3 = event(3, "cancelled", RETURNED, "payment_returned")
W1 = WebhookReceipt(
    ref="W1",
    payment_id=PAYMENT,
    receipt_id="rc_1",
    event_id="ev_1",
    status="payout_completed",
    statusDetails=None,
    received_at=START + timedelta(seconds=2),
    observed_at=START + timedelta(seconds=2),
)
W2 = WebhookReceipt(
    ref="W2",
    payment_id=PAYMENT,
    receipt_id="rc_2",
    event_id="ev_3",
    status="cancelled",
    statusDetails="payment_returned",
    received_at=RETURNED + timedelta(minutes=1),
    observed_at=RETURNED + timedelta(minutes=1),
)


def evidence(
    events=(P1, P2, P3),
    receipts=(W1,),
    *,
    cutoff=END,
    view=L1,
    history=None,
    search=None,
    provider="ok",
    ingress="ok",
):
    scope = CaseScope(
        run_id="run_s07",
        scope_id="demo",
        merchant_id="m_demo",
        environment="sandbox",
        account="acct_demo",
        payout_id="po_1042",
        attempt_id="a_1",
        destination="wh_1",
        family="payment_status_update",
        start=START,
        as_of=cutoff,
        fixture_revision="A",
        rules_version="1",
        policy_version="1",
    )
    bounds = (START, cutoff)

    def lookup(source, ref, coverage, records, outcome="ok"):
        return LookupResult(
            schema_version="1",
            source=source,
            query_ref=ref,
            queried_id="po_1042" if source == "internal" else PAYMENT,
            as_of=cutoff,
            outcome=outcome,
            reason_code=None if outcome == "ok" else outcome,
            coverage=coverage if outcome == "ok" else UnknownCoverage(kind="unknown"),
            records=records,
        )

    return EvidenceSet(
        scope=scope,
        attempt=AttemptRef(attempt_id="a_1", provider_payment_id=PAYMENT),
        internal=lookup(
            "internal", "LQ1", PointCoverage(kind="point", as_of=cutoff), (view,)
        ),
        provider=lookup(
            "provider",
            "U1" if provider == "unavailable" else "PQ1",
            history
            or IntervalCoverage(
                kind="interval",
                completeness="complete",
                requested=bounds,
                covered=bounds,
            ),
            events,
            provider,
        ),
        ingress=lookup(
            "ingress",
            "WQ1",
            search
            or IngressCoverage(
                kind="interval",
                completeness="complete",
                requested=bounds,
                covered=bounds,
                account="acct_demo",
                destination="wh_1",
                family="payment_status_update",
            ),
            receipts,
            ingress,
        ),
    )


def facts(assessment):
    assert len(assessment.findings) == 6
    return {
        f.id: (f.value, f.reason_code, f.rule_id, f.refs) for f in assessment.findings
    }


CREDITS = {
    "beneficiary_credit": ("unverified", "outside_scope", "F10", ()),
    "merchant_recredit": ("unverified", "outside_scope", "F10", ()),
}


def test_s07_01_baseline_is_frozen_and_cited():
    case = evidence()
    original = case.model_dump_json()
    result = evaluate(case, "1")
    assert case.model_dump_json() == original
    assert result.scope == case.scope
    assert result.rules_version == "1"
    assert result.ingress_coverage == case.ingress.coverage
    assert facts(result) == {
        "internal_status": ("completed", "internal_view", "F01", ("L1",)),
        "provider_outcome": ("returned", "payment_returned", "F04", ("P3",)),
        "status_mismatch": ("confirmed", "returned_and_completed", "F06", ("P3", "L1")),
        "return_receipt": (
            "no_match_in_window",
            "complete_search",
            "F08",
            ("P3", "WQ1"),
        ),
        **CREDITS,
    }
    assert [
        (t.source, t.ref, t.at, t.status, t.statusDetails) for t in result.timeline
    ] == [
        ("provider", "P1", START, "payout_completed", None),
        ("ingress", "W1", START + timedelta(seconds=2), "payout_completed", None),
        ("internal", "L1", START + timedelta(seconds=3), "completed", None),
        ("provider", "P2", FAILED, "failed", None),
        ("provider", "P3", RETURNED, "cancelled", "payment_returned"),
    ]
    assert all(t.at.tzinfo == UTC for t in result.timeline)
    assert isinstance(result.findings, tuple) and isinstance(result.timeline, tuple)
    with pytest.raises(ValidationError):
        result.findings[0].value = "paid"
    with pytest.raises(ValidationError):
        result.timeline[0].status = "paid"
    for order in permutations((P1, P2, P3)):
        assert (
            evaluate(evidence(order), "1").model_dump_json() == result.model_dump_json()
        )


def test_s07_02_earlier_cutoff_failure_only():
    result = evaluate(
        evidence((P1, P2), cutoff=datetime(2026, 12, 16, 8, 45, tzinfo=UTC)), "1"
    )
    assert facts(result) == {
        "internal_status": ("completed", "internal_view", "F01", ("L1",)),
        "provider_outcome": ("failed", "failed", "F03", ("P2",)),
        "status_mismatch": (
            "unestablished",
            "mismatch_unestablished",
            "F06",
            ("P2", "L1"),
        ),
        "return_receipt": ("unverified", "no_confirmed_return", "F09", ("P2", "WQ1")),
        **CREDITS,
    }
    assert tuple(t.ref for t in result.timeline) == ("P1", "W1", "L1", "P2")
    assert "P3" not in result.model_dump_json()


def test_s07_02_dispatch_is_only_sent():
    result = facts(evaluate(evidence((P1,)), "1"))
    assert result["provider_outcome"] == ("sent", "payout_completed", "F02", ("P1",))
    assert result.items() >= CREDITS.items()


@pytest.mark.parametrize(
    "history",
    [
        IntervalCoverage(
            kind="interval",
            completeness="partial",
            requested=(START, END),
            covered=(START, RETURNED),
        ),
        UnknownCoverage(kind="unknown"),
    ],
)
def test_s07_02_partial_history_overrides_visible_return(history):
    result = evaluate(evidence(history=history), "1")
    assert result.timeline[-1].ref == "P3"
    assert facts(result)["provider_outcome"] == (
        "unverified",
        "incomplete_history",
        "F05",
        ("PQ1", "P3"),
    )
    assert facts(result)["return_receipt"][2] == "F09"


@pytest.mark.parametrize(
    "receipts,receipt_fact",
    [
        ((W1,), ("unverified", "no_confirmed_return", "F09", ("U1", "WQ1"))),
        ((W1, W2), ("recorded", "matching_receipt", "F07", ("W2",))),
    ],
)
def test_s07_03_unavailable_provider_is_independent_of_ingress(receipts, receipt_fact):
    result = evaluate(evidence((), receipts, provider="unavailable"), "1")
    assert facts(result) == {
        "internal_status": ("completed", "internal_view", "F01", ("L1",)),
        "provider_outcome": ("unverified", "unavailable", "F05", ("U1",)),
        "status_mismatch": (
            "unestablished",
            "mismatch_unestablished",
            "F06",
            ("U1", "L1"),
        ),
        "return_receipt": receipt_fact,
        **CREDITS,
    }
    assert all(t.source != "provider" for t in result.timeline)
    assert {"L1", "W1"} <= {t.ref for t in result.timeline}


def partial_search(end):
    return IngressCoverage(
        kind="interval",
        completeness="partial",
        requested=(START, END),
        covered=(START, end),
        account="acct_demo",
        destination="wh_1",
        family="payment_status_update",
    )


@pytest.mark.parametrize(
    "search",
    [
        partial_search(RETURNED - timedelta(minutes=1)),
        partial_search(END - timedelta(seconds=1)),
        UnknownCoverage(kind="unknown"),
    ],
)
def test_s07_04_partial_log_prevents_absence(search):
    result = evaluate(evidence(search=search), "1")
    assert result.ingress_coverage == search
    assert facts(result)["provider_outcome"] == (
        "returned",
        "payment_returned",
        "F04",
        ("P3",),
    )
    assert facts(result)["return_receipt"] == (
        "unverified",
        "incomplete_coverage",
        "F09",
        ("P3", "WQ1"),
    )


def test_s07_04_repeat_deliveries_have_canonical_support_in_partial_log():
    search = partial_search(RETURNED + timedelta(minutes=2))
    w3 = W2.model_copy(update={"ref": "W3", "receipt_id": "rc_3"})
    first = evaluate(evidence(receipts=(W1, W2, w3), search=search), "1")
    second = evaluate(evidence(receipts=(w3, W2, W1), search=search), "1")
    assert first == second
    assert facts(first)["return_receipt"] == (
        "recorded",
        "matching_receipt",
        "F07",
        ("W2", "W3"),
    )
    assert facts(first).items() >= CREDITS.items()


def test_s07_05_another_cancellation_is_unsupported():
    other = event(4, "cancelled", RETURNED, "merchant_cancelled")
    result = facts(evaluate(evidence((P1, P2, other)), "1"))
    assert result["provider_outcome"] == (
        "unverified",
        "unsupported_status",
        "F05",
        ("PQ1", "P4"),
    )
    assert result["status_mismatch"][0] == "unestablished"
    assert result["return_receipt"][2] == "F09"
    assert result.items() >= CREDITS.items()


def test_s07_05_display_order_cannot_break_a_conflict():
    conflict = event(4, "failed", RETURNED)
    result = evaluate(evidence((P1, P3, conflict)), "1")
    assert result == evaluate(evidence((conflict, P3, P1)), "1")
    assert facts(result)["provider_outcome"] == (
        "unverified",
        "indeterminate_latest",
        "F05",
        ("PQ1", "P3", "P4"),
    )
    assert facts(result)["status_mismatch"][0] == "unestablished"
    assert facts(result)["return_receipt"][2] == "F09"
    assert facts(result).items() >= CREDITS.items()


@pytest.mark.parametrize(
    "provider,reason",
    [
        ("not_found", "not_found"),
        ("ok", "indeterminate_latest"),
    ],
)
def test_s07_02_no_provider_records_cites_only_query(provider, reason):
    result = facts(evaluate(evidence((), provider=provider), "1"))
    assert result["provider_outcome"] == ("unverified", reason, "F05", ("PQ1",))
    assert result["return_receipt"] == (
        "unverified",
        "no_confirmed_return",
        "F09",
        ("PQ1", "WQ1"),
    )


@pytest.mark.parametrize(
    "ingress,expected",
    [
        ("ok", ("no_match_in_window", "complete_search", "F08", ("P3", "WQ1"))),
        ("unavailable", ("unverified", "incomplete_coverage", "F09", ("P3", "WQ1"))),
    ],
)
def test_s07_04_empty_search_and_inaccessible_log(ingress, expected):
    result = evaluate(evidence(receipts=(), ingress=ingress), "1")
    assert facts(result)["return_receipt"] == expected


@pytest.mark.parametrize(
    "change,rule,refs",
    [
        ({"event_id": "ev_2"}, "F08", ("P3", "WQ1")),
        ({"status": "failed"}, "F08", ("P3", "WQ1")),
        ({"statusDetails": "other"}, "F08", ("P3", "WQ1")),
        ({"event_id": None}, "F07", ("W2",)),
        ({}, "F07", ("W2",)),
    ],
)
def test_s07_04_matching_requires_explicit_return_and_compatible_id(change, rule, refs):
    case = evidence(receipts=(W1, W2.model_copy(update=change)))
    assert facts(evaluate(case, "1"))["return_receipt"][2:] == (rule, refs)


def test_s07_04_only_a_timed_return_can_support_an_absence():
    undated = event(3, "cancelled", None, "payment_returned")
    result = evaluate(evidence((undated,)), "1")
    assert result.timeline[-1].at is None
    assert facts(result)["provider_outcome"] == (
        "returned",
        "payment_returned",
        "F04",
        ("P3",),
    )
    assert facts(result)["return_receipt"] == (
        "unverified",
        "unknown_return_time",
        "F09",
        ("P3", "WQ1"),
    )


def test_s07_05_undated_is_never_assumed_to_be_latest():
    undated = event(4, "failed", None)
    result = evaluate(evidence((undated, P2, P3)), "1")
    assert [(t.ref, t.at) for t in result.timeline[-2:]] == [
        ("P3", RETURNED),
        ("P4", None),
    ]
    assert facts(result)["provider_outcome"] == (
        "unverified",
        "indeterminate_latest",
        "F05",
        ("PQ1", "P3", "P4"),
    )


@pytest.mark.parametrize(
    "return_seq,failure_seq,expected,refs",
    [
        (1, 0, ("returned", "payment_returned", "F04", ("P3",)), ("P4", "P3")),
        (1, 2, ("failed", "failed", "F03", ("P4",)), ("P3", "P4")),
        (
            1,
            1,
            ("unverified", "indeterminate_latest", "F05", ("PQ1", "P3", "P4")),
            ("P3", "P4"),
        ),
        (
            1,
            None,
            ("unverified", "indeterminate_latest", "F05", ("PQ1", "P3", "P4")),
            ("P3", "P4"),
        ),
    ],
)
def test_s07_05_only_authoritative_sequence_can_resolve_a_tie(
    return_seq,
    failure_seq,
    expected,
    refs,
):
    failed = event(4, "failed", RETURNED, sequence=failure_seq)
    returned = event(3, "cancelled", RETURNED, "payment_returned", return_seq)
    result = evaluate(evidence((failed, P1, returned)), "1")
    assert result == evaluate(evidence((returned, failed, P1)), "1")
    assert tuple(t.ref for t in result.timeline[-2:]) == refs
    assert facts(result)["provider_outcome"] == expected


def test_s07_05_agreeing_latest_events_do_not_conflict():
    result = evaluate(evidence((event(4, "failed", FAILED), P2, P1)), "1")
    assert facts(result)["provider_outcome"] == (
        "failed",
        "failed",
        "F03",
        ("P2", "P4"),
    )


def test_s07_05_old_conflict_superseded_and_raw_view_preserved():
    view = L1.model_copy(update={"status": "pending"})
    case = evidence((P3, P2, event(4, "payout_completed", FAILED)), view=view)
    result = facts(evaluate(case, "1"))
    assert result["internal_status"] == ("pending", "internal_view", "F01", ("L1",))
    assert result["provider_outcome"][0] == "returned"
    assert result["status_mismatch"][0] == "unestablished"


@pytest.mark.parametrize("version,pinned", [("2", "1"), ("1", "2"), ("2", "2")])
def test_s07_01_unknown_or_unbound_version_is_an_error(version, pinned):
    case = evidence()
    scope = case.scope.model_copy(update={"rules_version": pinned})
    with pytest.raises(ValueError):
        evaluate(case.model_copy(update={"scope": scope}), version)


@pytest.mark.parametrize(
    "change",
    [
        {"payout_id": "po_other"},
        {"attempt_id": "other"},
        {"start": START - timedelta(days=1)},
        {"as_of": END - timedelta(minutes=1)},
        {"account": "other"},
        {"destination": "wh_other"},
        {"family": "other"},
    ],
)
def test_s07_01_reject_scope_drift(change):
    case = evidence(receipts=(W2,))
    scope = case.scope.model_copy(update=change)
    with pytest.raises(ValueError):
        evaluate(case.model_copy(update={"scope": scope}), "1")


@pytest.mark.parametrize("field", ["occurred_at", "observed_at", "payment_id"])
def test_s07_01_corrupted_observation_must_stop_evaluation(field):
    # Emulate a leak after validation. A normal LookupResult rejects this earlier.
    value = "pid_other" if field == "payment_id" else END + timedelta(microseconds=1)
    case = evidence()
    invalid = P3.model_copy(update={field: value})
    provider = case.provider.model_copy(update={"records": (P1, P2, invalid)})
    with pytest.raises(ValueError):
        evaluate(case.model_copy(update={"provider": provider}), "1")


def test_s07_01_reject_unbound_attempt_and_reused_citation():
    case = evidence()
    attempt = case.attempt.model_copy(update={"provider_payment_id": "pid_other"})
    with pytest.raises(ValueError):
        evaluate(case.model_copy(update={"attempt": attempt}), "1")
    with pytest.raises(ValueError):
        evaluate(evidence(receipts=(W2.model_copy(update={"ref": "P3"}),)), "1")


def test_s07_04_search_starting_after_return_cannot_prove_absence():
    old = event(3, "cancelled", START - timedelta(seconds=1), "payment_returned")
    result = evaluate(evidence((old,)), "1")
    assert facts(result)["return_receipt"] == (
        "unverified",
        "incomplete_coverage",
        "F09",
        ("P3", "WQ1"),
    )


def through_admission(case):
    from payout_detective.application.admission import admit

    calls = []
    for index, (tool, argument, result) in enumerate(
        (
            ("get_payout", "payout_id", case.internal),
            ("get_provider_history", "provider_payment_id", case.provider),
            ("find_webhook_receipts", "provider_payment_id", case.ingress),
        ),
        start=1,
    ):
        at = END + timedelta(seconds=index)
        calls.append(
            CallRecord(
                run_id=case.scope.run_id,
                scope_id=case.scope.scope_id,
                fixture_revision="A",
                call_id=f"{'a' * 32}_{index}",
                sequence=index,
                tool=tool,
                arguments_json=json.dumps({argument: result.queried_id}),
                started_at=at,
                status="ok",
                retrieved_at=at,
                result=result,
            )
        )
    turn = TurnReceipt(
        run_id=case.scope.run_id,
        process_ok=True,
        envelope_ok=True,
        acknowledgment="DONE",
    )
    admitted = admit(case.scope, tuple(calls), turn)
    assert admitted.gathering == "complete", admitted.diagnostics
    return evaluate(admitted.evidence, "1")


def test_s07_01_admission_deduplicates_before_assessment():
    ordered = through_admission(evidence())
    shuffled = through_admission(evidence((P3, P1, P2)))
    repeated = through_admission(evidence((P3, P1, P3, P2, P1), (W1, W1)))
    assert ordered == shuffled == repeated == evaluate(evidence(), "1")
    assert tuple(t.ref for t in repeated.timeline) == ("P1", "W1", "L1", "P2", "P3")


def test_s07_01_reject_receipt_before_requested_window():
    early = W2.model_copy(update={"received_at": START - timedelta(microseconds=1)})
    with pytest.raises(ValueError):
        evaluate(evidence(receipts=(early,)), "1")


def test_s07_04_only_ingress_time_decides_chronology():
    # First observation can lag actual receipt. It cannot repair a causal inversion.
    early = W2.model_copy(update={"received_at": RETURNED - timedelta(microseconds=1)})
    result = facts(evaluate(evidence(receipts=(early,)), "1"))
    assert result["return_receipt"] == (
        "unverified",
        "inconsistent_chronology",
        "F09",
        ("P3", "W2", "WQ1"),
    )


def test_s07_04_inclusive_cutoff_applies_to_both_sources():
    at_cutoff = event(3, "cancelled", END, "payment_returned")
    receipt = W2.model_copy(update={"received_at": END, "observed_at": END})
    result = facts(evaluate(evidence((P1, at_cutoff), (receipt,)), "1"))
    assert result["provider_outcome"] == (
        "returned",
        "payment_returned",
        "F04",
        ("P3",),
    )
    assert result["return_receipt"] == ("recorded", "matching_receipt", "F07", ("W2",))
