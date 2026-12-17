"""Admit one immutable investigation from completed, scoped business reads."""

import re

from payout_detective.adapters.contracts import PayoutArgs, ProviderArgs, parse_json
from payout_detective.domain.model import (
    AttemptRef,
    CallRecord,
    CaseScope,
    EvidenceSet,
    GatherResult,
    IngressCoverage,
    IntervalCoverage,
    LookupResult,
    Observation,
    PayoutView,
    ProviderEvent,
    SafeCall,
    TurnReceipt,
    UnknownCoverage,
    WebhookReceipt,
)

INTERNAL = "get_payout"
PROVIDER = "get_provider_history"
INGRESS = "find_webhook_receipts"
_SOURCES = {INTERNAL: "internal", PROVIDER: "provider", INGRESS: "ingress"}

# Match S10's full identifier grammar without assigning meaning to record prefixes.
_CITATION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}")
_OUTAGE_QUERIES = {"internal": "LQ1", "provider": "U1", "ingress": "WQ1"}


def _check_availability(result: LookupResult) -> None:
    """Match the source's empty response, including the lack of search coverage."""
    if result.outcome == "unavailable":
        expected = (_OUTAGE_QUERIES[result.source], f"{result.source}_unavailable")
    elif result.source == "provider" and result.outcome == "not_found":
        expected = ("PQ1", "provider_not_found")
    else:
        if result.source == "ingress" and result.outcome != "ok":
            raise ValueError("unsupported ingress outcome")
        if result.query_ref == "U1":
            raise ValueError("unexpected outage citation")
        return

    if (result.query_ref, result.reason_code) != expected or not isinstance(
        result.coverage, UnknownCoverage
    ):
        raise ValueError("inconsistent source availability")


def checked_argument(scope: CaseScope, call: CallRecord, mapped_id: str | None) -> str:
    """Only a single, exact, authorized ID can appear in the safe projection."""
    if call.tool == INTERNAL:
        actual = parse_json(PayoutArgs, call.arguments_json).payout_id
        expected = scope.payout_id
    elif call.tool in (PROVIDER, INGRESS):
        actual = parse_json(ProviderArgs, call.arguments_json).provider_payment_id
        expected = mapped_id
    else:
        raise ValueError("unknown tool")
    if actual != expected:
        raise ValueError("unbound id")
    return actual


def check_result(
    scope: CaseScope, tool: str, argument: str, result: LookupResult
) -> None:
    """Bind an already schema-validated observation to the host's request."""
    if (
        result.source != _SOURCES[tool]
        or result.queried_id != argument
        or result.as_of != scope.as_of
    ):
        raise ValueError("wrong lookup")
    _check_availability(result)
    if not _CITATION.fullmatch(result.query_ref):
        raise ValueError("unsafe query citation")
    coverage = result.coverage
    if isinstance(coverage, IntervalCoverage):
        if coverage.requested != (scope.start, scope.as_of):
            raise ValueError("wrong interval")
        if isinstance(coverage, IngressCoverage) and (
            coverage.account != scope.account
            or coverage.destination != scope.destination
            or coverage.family != scope.family
        ):
            raise ValueError("wrong ingress scope")
    for row in result.records:
        if not _CITATION.fullmatch(row.ref):
            raise ValueError("unsafe record citation")
        if isinstance(row, PayoutView) and row.attempt_id != scope.attempt_id:
            raise ValueError("wrong attempt")
        if isinstance(row, ProviderEvent) and (
            row.observed_at < scope.start
            or (row.occurred_at is not None and row.occurred_at < scope.start)
        ):
            raise ValueError("provider record outside window")
        if isinstance(row, WebhookReceipt) and row.received_at < scope.start:
            raise ValueError("receipt outside window")


def _identity(row: Observation) -> str:
    if isinstance(row, PayoutView):
        return row.attempt_id
    if isinstance(row, ProviderEvent):
        return row.event_id
    return row.receipt_id


def _canonical(result: LookupResult, citations: set[str]) -> LookupResult:
    # A stable ID is source-local. A citation is unique across the investigation.
    distinct: dict[str, Observation] = {}
    for row in result.records:
        if distinct.setdefault(_identity(row), row) != row:
            raise ValueError("conflicting observation")
    records = tuple(distinct.values())
    for ref in (result.query_ref, *(row.ref for row in records)):
        if ref in citations:
            raise ValueError("reused citation")
        citations.add(ref)
    return result.model_copy(update={"records": records})


def _check_status(call: CallRecord) -> None:
    if call.status == "pending":
        if (
            call.retrieved_at is not None
            or call.result is not None
            or call.error_code is not None
        ):
            raise ValueError("invalid pending record")
        return
    if call.retrieved_at is None or call.retrieved_at < call.started_at:
        raise ValueError("invalid completion time")
    if call.status == "ok":
        if call.result is None or call.error_code is not None:
            raise ValueError("invalid success record")
    elif (
        call.result is not None
        or not call.error_code
        or call.error_code in ("invalid_arguments", "invalid_result")
    ):
        raise ValueError("invalid failure record")


def _collect(
    scope: CaseScope, calls: tuple[CallRecord, ...], summary: list[SafeCall]
) -> dict[str, LookupResult]:
    seen_ids: set[str] = set()
    citations: set[str] = set()
    remaining = {INTERNAL}
    mapped_id = None
    results = {}
    previous = None
    for sequence, raw in enumerate(calls, start=1):
        # Recheck nested data even for injected, already-constructed model copies.
        call = CallRecord.model_validate(raw.model_dump())
        if (
            call.run_id != scope.run_id
            or call.scope_id != scope.scope_id
            or call.fixture_revision != scope.fixture_revision
            or call.call_id in seen_ids
            or call.sequence != sequence
            or call.tool not in remaining
            or (previous is not None and call.started_at < previous)
            or (call.status == "pending" and sequence != len(calls))
        ):
            raise ValueError("inconsistent call")
        _check_status(call)
        seen_ids.add(call.call_id)
        previous = call.retrieved_at
        remaining.remove(call.tool)
        argument = checked_argument(scope, call, mapped_id)
        if call.result is None:
            if call.status == "pending":
                error = "pending"
            elif call.error_code in ("EACCES", "ENOENT"):
                error = call.error_code
            else:
                error = "read_failed"
            summary.append(
                SafeCall(tool=call.tool, queried_id=argument, error_code=error)
            )
            continue

        check_result(scope, call.tool, argument, call.result)
        result = _canonical(call.result, citations)
        results[call.tool] = result
        if call.tool == INTERNAL and result.outcome == "ok":
            mapped_id = result.records[0].provider_payment_id
            remaining.update((PROVIDER, INGRESS))
        summary.append(
            SafeCall(
                tool=call.tool,
                queried_id=argument,
                refs=(result.query_ref, *(row.ref for row in result.records)),
            )
        )
    return results


def admit(
    scope: CaseScope, calls: tuple[CallRecord, ...], turn_receipt: TurnReceipt
) -> GatherResult:
    """Only a complete, acknowledged run may supply an EvidenceSet to S07."""
    summary: list[SafeCall] = []
    try:
        turn = TurnReceipt.model_validate(turn_receipt.model_dump())
        if turn.run_id != scope.run_id:
            raise ValueError("wrong turn")
        results = _collect(scope, calls, summary)
    except (ValueError, TypeError, AttributeError, RecursionError):
        return GatherResult(
            gathering="invalid",
            diagnostics=("invalid_trace",),
            safe_call_summary=tuple(summary),
        )

    safe = tuple(summary)
    errors = tuple(call.error_code for call in safe if call.error_code)
    if not turn.process_ok or not turn.shutdown_confirmed:
        errors += ("turn_interrupted",)
    elif not turn.envelope_ok or turn.acknowledgment != "DONE":
        return GatherResult(
            gathering="invalid",
            diagnostics=(*errors, "invalid_ack"),
            safe_call_summary=safe,
        )

    internal = results.get(INTERNAL)
    if internal is not None and internal.outcome == "unavailable":
        errors += ("internal_unavailable",)
    if errors:
        return GatherResult(
            gathering="incomplete", diagnostics=errors, safe_call_summary=safe
        )
    if internal is not None and internal.outcome in ("not_found", "ambiguous"):
        return GatherResult(
            gathering="identity_unresolved",
            diagnostics=(internal.outcome,),
            safe_call_summary=safe,
        )
    if internal is None or PROVIDER not in results or INGRESS not in results:
        return GatherResult(
            gathering="incomplete",
            diagnostics=("missing_lookup",),
            safe_call_summary=safe,
        )
    mapping = internal.records[0]
    evidence = EvidenceSet(
        scope=scope,
        attempt=AttemptRef(
            attempt_id=mapping.attempt_id,
            provider_payment_id=mapping.provider_payment_id,
        ),
        internal=internal,
        provider=results[PROVIDER],
        ingress=results[INGRESS],
    )
    return GatherResult(gathering="complete", evidence=evidence, safe_call_summary=safe)
