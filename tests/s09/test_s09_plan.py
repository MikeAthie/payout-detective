"""Handwritten examples for S09. All evidence and decisions here are synthetic."""

from datetime import timedelta

import pytest

from payout_detective.adapters.contracts import demo_scope, parse_json
from payout_detective.application.plan import validate_plan
from payout_detective.domain.model import (
    AcceptedPlan,
    Check,
    ExplanationInput,
    ExplanationPlan,
    FinancialAssessment,
    Finding,
    IngressCoverage,
    Rejection,
    RoutingDecision,
    TimelineEntry,
)

TOKEN = "demo_turn_2"
OPS = "Payments Operations"
VERIFY = ("verify_return", "provider_outcome", ("P3",))
RECREDIT = ("verify_recredit", "merchant_recredit", ())
COMPARE = ("compare_delivery", "return_receipt", ("P3", "WQ1"))
LINKS = (VERIFY, RECREDIT, COMPARE)
EMPHASIS = ("status_mismatch", "return_receipt")
MISSED = "missed_update_possible"
DELAY = "processing_delay_possible"


def finding(name, value, rule, refs, reason):
    return Finding(id=name, value=value, rule_id=rule, refs=refs, reason_code=reason)


def baseline():
    scope = demo_scope("run-09")
    window = (scope.start, scope.as_of)
    assessment = FinancialAssessment(
        scope=scope,
        rules_version="1",
        timeline=(),
        ingress_coverage=IngressCoverage(
            kind="interval",
            completeness="complete",
            requested=window,
            covered=window,
            account=scope.account,
            family=scope.family,
            destination=scope.destination,
        ),
        findings=(
            finding("internal_status", "completed", "F01", ("L1",), "internal_view"),
            finding("provider_outcome", "returned", "F04", ("P3",), "payment_returned"),
            finding("status_mismatch", "confirmed", "F06", ("P3", "L1"), "returned_and_completed"),
            finding(
                "return_receipt", "no_match_in_window", "F08", ("P3", "WQ1"), "complete_search"
            ),
            finding("beneficiary_credit", "unverified", "F10", (), "outside_scope"),
            finding("merchant_recredit", "unverified", "F10", (), "outside_scope"),
        ),
    )
    route = RoutingDecision(
        policy_version="1",
        rule_id="R03",
        disposition="keep_open",
        primary=OPS,
        supporting="Engineering",
        checks=(
            Check(id="verify_return", team=OPS),
            Check(id="verify_recredit", team=OPS),
            Check(id="compare_delivery", team="Engineering"),
        ),
    )
    return ExplanationInput(
        turn_token=TOKEN,
        assessment=assessment,
        route=route,
        reference_index=("LQ1", "L1", "PQ1", "P1", "P2", "P3", "WQ1", "W1"),
    )


def candidate(links=LINKS, *, emphasis=EMPHASIS, hypothesis=MISSED):
    return ExplanationPlan(
        turn_token=TOKEN,
        emphasis=emphasis,
        hypothesis=hypothesis,
        links=links,
    )


def test_s09_01_accept_example_and_reject_replay():
    context = baseline()
    plan = candidate()
    assert validate_plan(plan, context) == AcceptedPlan(
        emphasis=EMPHASIS,
        hypothesis=MISSED,
        links=LINKS,
    )
    fresh = context.model_copy(update={"turn_token": "next_turn"})
    assert validate_plan(plan, fresh) == Rejection(reason_code="stale_token")


def test_s09_01_empty_emphasis_preserves_route_and_finding_reference_order():
    reversed_gap = ("compare_delivery", "return_receipt", ("WQ1", "P3"))
    plan = candidate((reversed_gap, RECREDIT, VERIFY), emphasis=())
    assert validate_plan(plan, baseline()) == AcceptedPlan(
        emphasis=(),
        hypothesis=MISSED,
        links=LINKS,
    )


def test_s09_02_real_reference_for_wrong_fact_rejects_entire_plan():
    plan = candidate((("verify_return", "provider_outcome", ("P1",)), RECREDIT, COMPARE))
    assert validate_plan(plan, baseline()) == Rejection(reason_code="wrong_evidence")


def replace_findings(context, *changed):
    by_id = {item.id: item for item in changed}
    findings = tuple(by_id.get(item.id, item) for item in context.assessment.findings)
    assessment = context.assessment.model_copy(update={"findings": findings})
    return context.model_copy(update={"assessment": assessment})


@pytest.mark.parametrize(
    "changes",
    [
        {"emphasis": ("internal_status", "internal_status")},
        {"emphasis": ("paid",)},
        {"emphasis": ("provider_outcome", "paid")},
        {"links": LINKS[:-1]},
        {"links": (VERIFY, VERIFY, COMPARE)},
        {"links": (*LINKS, ("resend", "provider_outcome", ("P3",)))},
        {"links": (VERIFY, ("verify_recredit", "beneficiary_credit", ()), COMPARE)},
        {"links": (VERIFY, ("verify_recredit", "merchant_recredit", ("L1",)), COMPARE)},
        {"links": (VERIFY, RECREDIT, ("compare_delivery", "status_mismatch", ("P3", "L1")))},
        {"links": (VERIFY, RECREDIT, ("compare_delivery", "return_receipt", ("WQ1",)))},
        {"links": (VERIFY, RECREDIT, ("compare_delivery", "return_receipt", ("P3", "P3")))},
        {"links": (VERIFY, RECREDIT, ("compare_delivery", "return_receipt", ("P3", "WQ1", "W1")))},
        {"links": (("verify_return", "provider_outcome", ()), RECREDIT, COMPARE)},
        {"links": (("verify_return", "provider_outcome", ("private_text",)), RECREDIT, COMPARE)},
    ],
    ids=[
        "duplicate-emphasis",
        "paid",
        "extra-emphasis",
        "missing-check",
        "duplicate-check",
        "resend",
        "wrong-credit",
        "invented-credit-reference",
        "wrong-finding",
        "missing-return",
        "duplicate-return",
        "extra-receipt",
        "empty-return",
        "unknown-reference",
    ],
)
def test_s09_02_bad_choice_discards_every_link(changes):
    context = baseline()
    before = context.model_dump_json()
    rejected = validate_plan(candidate(**changes), context)
    assert isinstance(rejected, Rejection)
    assert rejected.reason_code in {"invalid_emphasis", "wrong_evidence"}
    assert context.model_dump_json() == before


@pytest.mark.parametrize(
    "change",
    [
        {"owner": "private_team"},
        {"paid": True},
        {"tool": "resend"},
        {"emphasis": "provider_outcome"},
        {"links": (("verify_return", "provider_outcome", ("P3",), "new owner"), *LINKS[1:])},
    ],
)
def test_s09_02_invalid_structure_cannot_bypass_decoder(change):
    # Simulate a broken adapter using an unchecked update on an otherwise valid plan.
    assert validate_plan(candidate().model_copy(update=change), baseline()) == Rejection(
        reason_code="invalid_plan",
    )


@pytest.mark.parametrize(
    "mutation",
    [
        lambda raw: raw + " beneficiary paid",
        lambda raw: "Here is my plan " + raw,
        lambda raw: raw + raw,
        lambda raw: raw.replace("{", '{"turn_token":"old",'),
        lambda raw: raw.replace("{", '{"beneficiary_credit":"paid",'),
        lambda raw: raw.replace("{", '{"owner":"Other",'),
        lambda raw: raw.replace("{", '{"tool_calls":[{"name":"resend"}],'),
        lambda raw: raw.replace('"P3"', "3"),
        lambda raw: raw.replace('"hypothesis":"missed_update_possible",', ""),
        lambda raw: raw.replace('"missed_update_possible"', "null"),
        lambda raw: raw.replace('"missed_update_possible"', '""'),
    ],
    ids=[
        "trailing-prose",
        "leading-prose",
        "two-objects",
        "duplicate-token",
        "credit-claim",
        "owner",
        "tool-call",
        "number",
        "missing-hypothesis",
        "null-hypothesis",
        "empty-hypothesis",
    ],
)
def test_s09_02_strict_wire_contract_rejects_before_semantic_validation(mutation):
    raw = candidate().model_dump_json()
    assert parse_json(ExplanationPlan, raw) == candidate()
    with pytest.raises(ValueError):
        parse_json(ExplanationPlan, mutation(raw))


@pytest.mark.parametrize("missing", ["P3", "WQ1"])
def test_s09_02_reference_must_resolve_in_this_run(missing):
    context = baseline()
    refs = tuple(ref for ref in context.reference_index if ref != missing)
    incomplete = context.model_copy(update={"reference_index": refs})
    assert validate_plan(candidate(), incomplete) == Rejection(reason_code="wrong_evidence")


@pytest.mark.parametrize(
    "value,reason,refs",
    [
        ("paid", "outside_scope", ()),
        ("unverified", "not_found", ()),
        ("unverified", "outside_scope", ("L1",)),
    ],
)
def test_s09_02_recredit_only_explains_unverified_outside_scope(value, reason, refs):
    context = replace_findings(baseline(), finding("merchant_recredit", value, "F10", refs, reason))
    plan = candidate((VERIFY, ("verify_recredit", "merchant_recredit", refs), COMPARE))
    assert validate_plan(plan, context) == Rejection(reason_code="wrong_evidence")


@pytest.mark.parametrize(
    "item",
    [
        finding("provider_outcome", "paid", "F04", ("P3",), "payment_returned"),
        finding("provider_outcome", "returned", "F03", ("P3",), "failed"),
        finding("return_receipt", "recorded", "F07", ("P3", "WQ1"), "matching_receipt"),
        finding("merchant_recredit", "unverified", "F09", (), "outside_scope"),
    ],
)
def test_s09_02_correct_refs_cannot_authorize_an_incompatible_finding(item):
    context = replace_findings(baseline(), item)
    assert validate_plan(candidate(hypothesis="none"), context) == Rejection(
        reason_code="wrong_evidence",
    )


TRACE = ("trace_processing", "return_receipt", ("W2",))
INSPECT = ("inspect_coverage", "return_receipt", ("P3", "WQ1"))
RECHECK = ("recheck_provider", "provider_outcome", ("U1",))
RECORDED = finding("return_receipt", "recorded", "F07", ("W2",), "matching_receipt")
UNKNOWN = finding("return_receipt", "unverified", "F09", ("P3", "WQ1"), "incomplete_coverage")


def engineering(check, receipt):
    context = replace_findings(baseline(), receipt)
    checks = (*context.route.checks[:2], Check(id=check, team="Engineering"))
    index = tuple(dict.fromkeys((*context.reference_index, *receipt.refs)))
    return context.model_copy(
        update={
            "route": context.route.model_copy(update={"checks": checks}),
            "reference_index": index,
        }
    )


def single_check(provider, *, rule="R04", positive_ingress=False):
    refs = provider.refs
    context = replace_findings(
        baseline(),
        provider,
        finding("status_mismatch", "unestablished", "F06", (*refs, "L1"), "mismatch_unestablished"),
        RECORDED
        if positive_ingress
        else finding(
            "return_receipt",
            "unverified",
            "F09",
            (*refs, "WQ1"),
            "no_confirmed_return",
        ),
    )
    team, check = (OPS, "recheck_provider") if rule == "R04" else ("Support", "review_evidence")
    route = RoutingDecision(
        policy_version="1",
        rule_id=rule,
        disposition="keep_open",
        primary=team,
        supporting=None,
        checks=(Check(id=check, team=team),),
    )
    index = ("LQ1", "L1", *refs, "WQ1", "W1")
    return context.model_copy(
        update={
            "route": route,
            "reference_index": (*index, "W2") if positive_ingress else index,
        }
    )


@pytest.mark.parametrize(
    "context,branch,allowed",
    [
        (baseline(), COMPARE, MISSED),
        (engineering("inspect_coverage", UNKNOWN), INSPECT, None),
        (engineering("trace_processing", RECORDED), TRACE, DELAY),
    ],
    ids=["A", "D", "E"],
)
@pytest.mark.parametrize("choice", ["none", MISSED, DELAY, "provider_caused_it"])
def test_s09_03_hypotheses_require_matched_findings(context, branch, allowed, choice):
    links = (VERIFY, RECREDIT, branch)
    result = validate_plan(candidate(links, hypothesis=choice), context)
    if choice in ("none", allowed):
        assert result == AcceptedPlan(emphasis=EMPHASIS, hypothesis=choice, links=links)
    else:
        assert result == Rejection(reason_code="unsupported_hypothesis")


@pytest.mark.parametrize("positive_ingress", [False, True], ids=["B", "U1-with-W2"])
def test_s09_03_ingress_alone_never_authorizes_a_processing_claim(positive_ingress):
    provider = finding("provider_outcome", "unverified", "F05", ("U1",), "unavailable")
    context = single_check(provider, positive_ingress=positive_ingress)
    plan = candidate((RECHECK,), hypothesis="none")
    assert validate_plan(plan, context) == AcceptedPlan(
        emphasis=EMPHASIS,
        hypothesis="none",
        links=(RECHECK,),
    )
    for choice in (MISSED, DELAY):
        assert validate_plan(candidate((RECHECK,), hypothesis=choice), context) == Rejection(
            reason_code="unsupported_hypothesis",
        )
    for links in ((TRACE,), (RECHECK, TRACE), (("recheck_provider", "return_receipt", ("W2",)),)):
        assert validate_plan(candidate(links, hypothesis="none"), context) == Rejection(
            reason_code="wrong_evidence",
        )


def test_s09_03_latest_failure_authorizes_only_current_provider_evidence():
    provider = finding("provider_outcome", "failed", "F03", ("P2",), "failed")
    context = single_check(provider)
    current = (("recheck_provider", "provider_outcome", ("P2",)),)
    assert validate_plan(candidate(current, hypothesis="none"), context) == AcceptedPlan(
        emphasis=EMPHASIS,
        hypothesis="none",
        links=current,
    )
    assert validate_plan(candidate((RECHECK,), hypothesis="none"), context) == Rejection(
        reason_code="wrong_evidence",
    )


def test_s09_03_trace_requires_every_matching_receipt_in_any_order():
    repeated = finding("return_receipt", "recorded", "F07", ("W2", "W3"), "matching_receipt")
    context = engineering("trace_processing", repeated)
    partial = candidate((VERIFY, RECREDIT, TRACE), hypothesis=DELAY)
    assert validate_plan(partial, context) == Rejection(reason_code="wrong_evidence")
    full = candidate((VERIFY, RECREDIT, (*TRACE[:2], ("W3", "W2"))), hypothesis=DELAY)
    assert validate_plan(full, context) == AcceptedPlan(
        emphasis=EMPHASIS,
        hypothesis=DELAY,
        links=(VERIFY, RECREDIT, (*TRACE[:2], ("W2", "W3"))),
    )


@pytest.mark.parametrize(
    "mismatch",
    [
        finding("status_mismatch", "unestablished", "F06", ("P3", "L1"), "mismatch_unestablished"),
        finding("status_mismatch", "confirmed", "F05", ("P3", "L1"), "returned_and_completed"),
    ],
)
def test_s09_03_gap_alone_cannot_authorize_missed_update(mismatch):
    assert validate_plan(candidate(), replace_findings(baseline(), mismatch)) == Rejection(
        reason_code="unsupported_hypothesis",
    )


@pytest.mark.parametrize("refs", [("PQ1", "P2", "P3"), ("PQ1",)], ids=["conflict", "empty"])
def test_s09_04_review_requires_exact_query_and_event_references(refs):
    provider = finding("provider_outcome", "unverified", "F05", refs, "indeterminate_latest")
    context = single_check(provider, rule="R05")

    def review(citations):
        link = ("review_evidence", "provider_outcome", citations)
        return validate_plan(candidate((link,), hypothesis="none"), context)

    assert review(tuple(reversed(refs))) == AcceptedPlan(
        emphasis=EMPHASIS,
        hypothesis="none",
        links=(("review_evidence", "provider_outcome", refs),),
    )
    for i, ref in enumerate(refs):
        assert review((*refs, ref)) == Rejection(reason_code="wrong_evidence")
        assert review(refs[:i] + refs[i + 1 :]) == Rejection(reason_code="wrong_evidence")
    assert review((*refs, "WQ1")) == Rejection(reason_code="wrong_evidence")


def test_s09_04_fallback_can_explain_dispatch_without_claiming_credit():
    provider = finding("provider_outcome", "sent", "F02", ("P1",), "payout_completed")
    context = single_check(provider, rule="R05")
    links = (("review_evidence", "provider_outcome", ("P1",)),)
    credits = ("merchant_recredit", "beneficiary_credit")
    assert validate_plan(
        candidate(links, emphasis=credits, hypothesis="none"), context
    ) == AcceptedPlan(
        emphasis=credits,
        hypothesis="none",
        links=links,
    )


@pytest.mark.parametrize(
    "provider,rule",
    [
        (finding("provider_outcome", "unverified", "F05", ("PQ1",), "not_found"), "R04"),
        (finding("provider_outcome", "unverified", "F05", ("U1",), "unavailable"), "R05"),
        (finding("provider_outcome", "paid", "F02", ("P1",), "payout_completed"), "R05"),
        (finding("provider_outcome", "unverified", "F05", (), "indeterminate_latest"), "R05"),
    ],
)
def test_s09_04_never_link_incompatible_provider_evidence(provider, rule):
    context = single_check(provider, rule=rule)
    check = context.route.checks[0].id
    plan = candidate(((check, provider.id, provider.refs),), hypothesis="none")
    assert validate_plan(plan, context) == Rejection(reason_code="wrong_evidence")


@pytest.mark.parametrize("rule", ["R01", "R02", "unknown"])
def test_s09_02_explanations_require_a_complete_route(rule):
    context = baseline()
    route = context.route.model_copy(update={"rule_id": rule})
    rejected = validate_plan(candidate(), context.model_copy(update={"route": route}))
    assert isinstance(rejected, Rejection)


def test_s09_02_duplicate_route_check_cannot_hide_an_unrequested_action():
    context = baseline()
    first, second, _ = context.route.checks
    route = context.route.model_copy(update={"checks": (first, second, first)})
    plan = candidate((VERIFY, RECREDIT, ("resend", "provider_outcome", ("P3",))))
    rejected = validate_plan(plan, context.model_copy(update={"route": route}))
    assert isinstance(rejected, Rejection)


def test_s09_02_duplicate_finding_citations_cannot_reach_the_report():
    repeated = finding("provider_outcome", "returned", "F04", ("P3", "P3"), "payment_returned")
    context = replace_findings(baseline(), repeated)
    assert validate_plan(candidate(), context) == Rejection(reason_code="wrong_evidence")


@pytest.mark.parametrize(
    "change",
    [
        ("inspect_coverage", "return_receipt", ("WQ1",)),
        ("inspect_coverage", "return_receipt", ("P3", "W1")),
        ("compare_delivery", "return_receipt", ("P3", "WQ1")),
    ],
)
def test_s09_02_partial_coverage_requires_both_refs_and_the_assigned_check(change):
    context = engineering("inspect_coverage", UNKNOWN)
    plan = candidate((VERIFY, RECREDIT, change), hypothesis="none")
    assert validate_plan(plan, context) == Rejection(reason_code="wrong_evidence")


def test_s09_03_hypothesis_requires_run_local_mismatch_evidence():
    context = baseline()
    without_internal = tuple(ref for ref in context.reference_index if ref != "L1")
    context = context.model_copy(update={"reference_index": without_internal})
    assert isinstance(validate_plan(candidate(emphasis=()), context), Rejection)


@pytest.fixture
def case_e():
    context = engineering("trace_processing", RECORDED)
    start = context.assessment.scope.start
    rows = (
        ("provider", "P1", "payout_completed", timedelta()),
        ("ingress", "W1", "payout_completed", timedelta(seconds=2)),
        ("internal", "L1", "completed", timedelta(seconds=3)),
        ("provider", "P2", "failed", timedelta(hours=46, minutes=30)),
        ("provider", "P3", "cancelled", timedelta(hours=47)),
        ("ingress", "W2", "cancelled", timedelta(hours=47, minutes=1)),
    )
    timeline = tuple(
        TimelineEntry(
            source=source,
            ref=ref,
            at=start + offset,
            status=status,
            statusDetails="payment_returned" if status == "cancelled" else None,
        )
        for source, ref, status, offset in rows
    )
    assessment = context.assessment.model_copy(update={"timeline": timeline})
    return context.model_copy(update={"assessment": assessment})


@pytest.mark.parametrize("duplicate", ["P3", "W1", "WQ1"])
def test_s09_02_reference_index_rejects_duplicates(case_e, duplicate):
    index = (*case_e.reference_index, duplicate)
    context = case_e.model_copy(update={"reference_index": index})
    plan = candidate((VERIFY, RECREDIT, TRACE), hypothesis=DELAY)
    assert validate_plan(plan, context) == Rejection(reason_code="wrong_evidence")


@pytest.mark.parametrize("missing", ["P1", "P2", "W1", "all_queries", "all_unlinked"])
def test_s09_02_reference_index_covers_timeline_and_queries(case_e, missing):
    index = tuple(ref for ref in case_e.reference_index if ref != missing)
    if missing == "all_queries":
        index = tuple(entry.ref for entry in case_e.assessment.timeline)
    if missing == "all_unlinked":
        index = ("P3", "L1", "W2")
    context = case_e.model_copy(update={"reference_index": index})
    plan = candidate((VERIFY, RECREDIT, TRACE), hypothesis="none")
    assert validate_plan(plan, context) == Rejection(reason_code="wrong_evidence")


@pytest.mark.parametrize("bad", [None, " ", 1, ["extra"]])
def test_s09_02_reference_index_rejects_malformed_entries(case_e, bad):
    index = (*case_e.reference_index, bad)
    context = case_e.model_copy(update={"reference_index": index})
    plan = candidate((VERIFY, RECREDIT, TRACE), hypothesis=DELAY)
    assert validate_plan(plan, context) == Rejection(reason_code="wrong_evidence")


@pytest.mark.parametrize("queries", [("q-z", "q-x", "q-y"), ("q-z",)])
def test_s09_02_reference_index_allows_opaque_query_ids_in_any_order(case_e, queries):
    index = ("W2", "L1", "W1", "P3", *queries, "P2", "P1")
    context = case_e.model_copy(update={"reference_index": index})
    links = (VERIFY, RECREDIT, TRACE)
    assert validate_plan(candidate(links, hypothesis=DELAY), context) == AcceptedPlan(
        emphasis=EMPHASIS,
        hypothesis=DELAY,
        links=links,
    )


@pytest.mark.parametrize("kind", ["missing", "list"])
def test_s09_02_reference_index_requires_an_immutable_sequence(case_e, kind):
    index = None if kind == "missing" else list(case_e.reference_index)
    context = case_e.model_copy(update={"reference_index": index})
    plan = candidate((VERIFY, RECREDIT, TRACE), hypothesis=DELAY)
    assert validate_plan(plan, context) == Rejection(reason_code="wrong_evidence")


def test_s09_02_reference_index_cannot_replace_a_cited_query_with_another_id():
    context = baseline()
    index = tuple("different_query" if ref == "WQ1" else ref for ref in context.reference_index)
    context = context.model_copy(update={"reference_index": index})
    assert validate_plan(candidate(), context) == Rejection(reason_code="wrong_evidence")


def test_s09_02_reference_index_never_counts_record_links_as_queries():
    context = engineering("trace_processing", RECORDED)
    context = context.model_copy(update={"reference_index": ("P3", "L1", "W2")})
    plan = candidate((VERIFY, RECREDIT, TRACE), hypothesis=DELAY)
    assert validate_plan(plan, context) == Rejection(reason_code="wrong_evidence")


def test_s09_02_reference_index_valid_with_timeline_and_only_cited_query(case_e):
    context = baseline()
    timeline = case_e.assessment.timeline[:-1]
    assessment = context.assessment.model_copy(update={"timeline": timeline})
    index = ("L1", "P1", "P2", "P3", "W1", "WQ1")
    context = context.model_copy(update={"assessment": assessment, "reference_index": index})
    assert isinstance(validate_plan(candidate(), context), AcceptedPlan)
