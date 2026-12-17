"""Financial rules v1 for a single admitted payout attempt."""

from datetime import datetime
from typing import cast

from .model import (
    EvidenceSet,
    FinancialAssessment,
    Finding,
    IngressCoverage,
    IntervalCoverage,
    LookupResult,
    PayoutView,
    ProviderEvent,
    TimelineEntry,
    UnknownCoverage,
    WebhookReceipt,
)


def _check_scope(evidence: EvidenceSet, version: str) -> PayoutView:
    """Reject broken admission invariants before interpreting any status."""
    scope, attempt = evidence.scope, evidence.attempt
    if version != "1" or version != scope.rules_version:
        raise ValueError("unsupported or mismatched financial rules")
    if evidence.internal.outcome != "ok" or attempt.attempt_id != scope.attempt_id:
        raise ValueError("unresolved payout attempt")

    refs = []
    for query, source, payment in (
        (evidence.internal, "internal", scope.payout_id),
        (evidence.provider, "provider", attempt.provider_payment_id),
        (evidence.ingress, "ingress", attempt.provider_payment_id),
    ):
        # Reuse the shared checks for observation times, record types and payment IDs.
        query.check_source()
        if (
            query.source != source
            or query.queried_id != payment
            or query.as_of != scope.as_of
        ):
            raise ValueError("lookup outside payout scope")
        coverage = query.coverage
        if isinstance(coverage, IntervalCoverage) and coverage.requested != (
            scope.start,
            scope.as_of,
        ):
            raise ValueError("unexpected search interval")
        if isinstance(coverage, IngressCoverage) and (
            coverage.account != scope.account
            or coverage.destination != scope.destination
            or coverage.family != scope.family
        ):
            raise ValueError("unexpected ingress scope")
        refs.append(query.query_ref)
        refs.extend(r.ref for r in query.records)

    if len(refs) != len(set(refs)):
        raise ValueError("ambiguous evidence reference")
    view = cast(PayoutView, evidence.internal.records[0])
    if (
        view.attempt_id != attempt.attempt_id
        or view.provider_payment_id != attempt.provider_payment_id
    ):
        raise ValueError("inconsistent attempt mapping")
    return view


def _finding(
    name: str, value: str, reason: str, rule: str, refs: tuple[str, ...]
) -> Finding:
    return Finding(id=name, value=value, reason_code=reason, rule_id=rule, refs=refs)


def _timeline(
    view: PayoutView,
    events: tuple[ProviderEvent, ...],
    receipts: tuple[WebhookReceipt, ...],
) -> tuple[TimelineEntry, ...]:
    rows = [
        TimelineEntry(
            source="internal", ref=view.ref, at=view.updated_at, status=view.status
        )
    ]
    rows.extend(
        TimelineEntry(
            source="provider",
            ref=e.ref,
            at=e.occurred_at,
            status=e.status,
            statusDetails=e.statusDetails,
        )
        for e in events
    )
    rows.extend(
        TimelineEntry(
            source="ingress",
            ref=r.ref,
            at=r.received_at,
            status=r.status,
            statusDetails=r.statusDetails,
        )
        for r in receipts
    )
    return tuple(sorted(rows, key=lambda row: (row.at is None, row.at)))


def _complete(result: LookupResult, since: datetime | None = None) -> bool:
    return (
        result.outcome == "ok"
        and isinstance(result.coverage, IntervalCoverage)
        and result.coverage.completeness == "complete"
        and result.coverage.covered == result.coverage.requested
        and (since is None or result.coverage.covered[0] <= since)
    )


def _is_return(record: ProviderEvent | WebhookReceipt) -> bool:
    return record.status == "cancelled" and record.statusDetails == "payment_returned"


def _latest(events: tuple[ProviderEvent, ...]) -> tuple[ProviderEvent, ...]:
    """Retain all plausible latest observations. Display IDs cannot select a winner."""
    last_time = max(
        (e.occurred_at for e in events if e.occurred_at is not None), default=None
    )
    dated = tuple(
        e for e in events if e.occurred_at is not None and e.occurred_at == last_time
    )
    if len(dated) > 1 and all(e.sequence is not None for e in dated):
        last_sequence = max(e.sequence for e in dated if e.sequence is not None)
        dated = tuple(e for e in dated if e.sequence == last_sequence)
    return dated + tuple(e for e in events if e.occurred_at is None)


def _provider_outcome(
    query: LookupResult, latest: tuple[ProviderEvent, ...]
) -> Finding:
    refs = tuple(e.ref for e in latest)
    if query.outcome != "ok":
        reason = query.outcome
    elif not _complete(query):
        reason = "incomplete_history"
    elif len({(e.status, e.statusDetails) for e in latest}) != 1:
        reason = "indeterminate_latest"
    elif latest[0].status == "payout_completed":
        return _finding("provider_outcome", "sent", "payout_completed", "F02", refs)
    elif latest[0].status == "failed":
        return _finding("provider_outcome", "failed", "failed", "F03", refs)
    elif _is_return(latest[0]):
        return _finding("provider_outcome", "returned", "payment_returned", "F04", refs)
    else:
        reason = "unsupported_status"
    return _finding(
        "provider_outcome", "unverified", reason, "F05", (query.query_ref, *refs)
    )


def _return_receipt(
    query: LookupResult,
    receipts: tuple[WebhookReceipt, ...],
    outcome: Finding,
    latest: tuple[ProviderEvent, ...],
) -> Finding:
    returns = {e.event_id: e.occurred_at for e in latest if _is_return(e)}
    # All dated candidates share one time. Without an ID, compare against that
    # time if known. During an outage there is no provider clock to compare.
    timed_return = next((at for at in returns.values() if at is not None), None)
    matches, early = [], []
    for receipt in receipts:
        if not _is_return(receipt):
            continue
        if returns and receipt.event_id is not None and receipt.event_id not in returns:
            continue
        at = timed_return if receipt.event_id is None else returns.get(receipt.event_id)
        if at is not None and receipt.received_at < at:
            early.append(receipt.ref)
        else:
            matches.append(receipt.ref)
    if matches:
        return _finding(
            "return_receipt", "recorded", "matching_receipt", "F07", tuple(matches)
        )

    refs = (*outcome.refs, *early, query.query_ref)
    if early:
        reason = "inconsistent_chronology"
    elif outcome.value != "returned":
        reason = "no_confirmed_return"
    elif any(e.occurred_at is None for e in latest):
        reason = "unknown_return_time"
    elif not _complete(query, latest[0].occurred_at):
        reason = "incomplete_coverage"
    else:
        return _finding(
            "return_receipt", "no_match_in_window", "complete_search", "F08", refs
        )
    return _finding("return_receipt", "unverified", reason, "F09", refs)


def evaluate(evidence_set: EvidenceSet, rules_version: str) -> FinancialAssessment:
    """Assess only the immutable observations admitted by S06."""
    view = _check_scope(evidence_set, rules_version)
    provider, ingress = evidence_set.provider, evidence_set.ingress
    events = tuple(
        sorted(
            cast(tuple[ProviderEvent, ...], provider.records),
            key=lambda e: (
                e.occurred_at is None,
                e.occurred_at,
                e.sequence is None,
                e.sequence,
                e.event_id,
            ),
        )
    )
    receipts = tuple(
        sorted(
            cast(tuple[WebhookReceipt, ...], ingress.records),
            key=lambda r: (r.received_at, r.receipt_id),
        )
    )
    if any(r.received_at < evidence_set.scope.start for r in receipts):
        raise ValueError("receipt before requested window")
    latest = _latest(events)
    outcome = _provider_outcome(provider, latest)
    mismatch = outcome.value == "returned" and view.status == "completed"
    findings = (
        _finding("internal_status", view.status, "internal_view", "F01", (view.ref,)),
        outcome,
        _finding(
            "status_mismatch",
            "confirmed" if mismatch else "unestablished",
            "returned_and_completed" if mismatch else "mismatch_unestablished",
            "F06",
            (*outcome.refs, view.ref),
        ),
        _return_receipt(ingress, receipts, outcome, latest),
        _finding("beneficiary_credit", "unverified", "outside_scope", "F10", ()),
        _finding("merchant_recredit", "unverified", "outside_scope", "F10", ()),
    )
    return FinancialAssessment(
        scope=evidence_set.scope,
        rules_version=rules_version,
        findings=findings,
        timeline=_timeline(view, events, receipts),
        ingress_coverage=cast(IngressCoverage | UnknownCoverage, ingress.coverage),
    )
