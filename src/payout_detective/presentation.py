"""Python support-note templates. No raw model or tool text is interpolated."""

import re
from datetime import datetime

from payout_detective.domain.model import (
    AcceptedPlan,
    FinancialAssessment,
    Finding,
    IngressCoverage,
    InvestigationResult,
    RoutingDecision,
    SafeCall,
    TimelineEntry,
)

_FACTS = {
    ("internal_status", "completed"): "The internal view shows completed.",
    ("provider_outcome", "returned"): "The provider recorded a return.",
    ("provider_outcome", "sent"): "The provider recorded dispatch.",
    ("provider_outcome", "failed"): "The provider reported that the payout failed.",
    ("provider_outcome", "unverified"): "Provider outcome is unverified.",
    ("status_mismatch", "unestablished"): "A status mismatch is unproven.",
    ("return_receipt", "unverified"): "Receipt status remains unverified.",
    (
        "return_receipt",
        "recorded",
    ): "Ingress recorded the return receipt. Processing remains unverified.",
    ("status_mismatch", "confirmed"): "The internal status conflicts with the provider return.",
    (
        "return_receipt",
        "no_match_in_window",
    ): "No matching return receipt appears in the covered window.",
    ("beneficiary_credit", "unverified"): "Beneficiary credit remains unverified.",
    ("merchant_recredit", "unverified"): "Merchant re-credit remains unverified.",
}

_CHECKS = {
    "review_evidence": "Review the evidence.",
    "manual_review": "Perform a manual review.",
    "clarify_attempt": "Clarify the payout attempt.",
    "verify_return": "Verify the return.",
    "verify_recredit": "Verify merchant re-credit.",
    "recheck_provider": "Recheck the provider.",
    "inspect_coverage": "Inspect log coverage.",
    "trace_processing": "Trace processing.",
    "compare_delivery": "Compare delivery attempts with ingress.",
}

_HYPOTHESES = {
    "processing_delay_possible": "A processing delay could explain the discrepancy.",
    "missed_update_possible": "A missed update could explain the discrepancy.",
}


_TOOLS = {"get_payout", "get_provider_history", "find_webhook_receipts"}
_ERRORS = {"EACCES", "ENOENT", "invalid_arguments", "read_failed", "invalid_result", "pending"}
_IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}")


def diagnostic_finding(finding: Finding) -> dict:
    """The internal status is source text, unlike the host's fixed decision codes."""
    return {
        "id": _token(finding.id),
        "value": finding.value if (finding.id, finding.value) in _FACTS else "unsupported",
        "reason_code": _token(finding.reason_code),
        "rule_id": _token(finding.rule_id),
        "refs": tuple(map(_token, finding.refs)),
    }


def safe_tool(name: str) -> str:
    return name if name in _TOOLS else "unknown_tool"


def _token(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError("unsafe identifier")
    return value


def safe_calls(result: InvestigationResult) -> tuple[SafeCall, ...]:
    """S06 alone authorizes arguments. Never recover a withheld ID from the trace."""
    calls = []
    for call in result.safe_call_summary:
        tool = safe_tool(call.tool)
        identifier = call.queried_id
        if tool == "unknown_tool" or not _IDENTIFIER.fullmatch(identifier or ""):
            identifier = None
        error = call.error_code
        calls.append(
            SafeCall(
                tool=tool,
                queried_id=identifier,
                refs=tuple(ref for ref in call.refs if _IDENTIFIER.fullmatch(ref)),
                error_code=error if not error or error in _ERRORS else "lookup_error",
            )
        )
    return tuple(calls)


def _time(value: datetime | None) -> str:
    if value is None:
        return "Time unknown"
    return value.isoformat(sep=" ").removesuffix("+00:00") + " UTC"


def _cite(refs: tuple[str, ...]) -> str:
    return f" [{', '.join(map(_token, refs))}]" if refs else ""


def _event(entry: TimelineEntry, matching_receipts: tuple[str, ...]) -> str:
    if entry.status == "cancelled" and entry.statusDetails == "payment_returned":
        if entry.source == "ingress" and entry.ref in matching_receipts:
            return "Ingress logged a return update."
        if entry.source == "provider":
            return "Provider recorded a return."
    neutral = {
        "ingress": "Ingress logged an update.",
        "internal": "Internal view updated.",
        "provider": "Provider event recorded.",
    }
    return {
        ("provider", "payout_completed"): "Provider recorded dispatch.",
        ("provider", "failed"): "Provider recorded failure.",
        ("internal", "completed"): "Internal view showed completed.",
        ("ingress", "payout_completed"): "Ingress logged a completion update.",
    }.get((entry.source, entry.status), neutral[entry.source])


def _evidence(
    assessment: FinancialAssessment, plan: AcceptedPlan | None, queries: tuple[str, ...]
) -> list[str]:
    lines = ["", "Findings"]
    by_id = {finding.id: finding for finding in assessment.findings}
    priority = plan.emphasis if plan else ()
    for name in dict.fromkeys((*priority, *by_id)):
        finding = by_id[name]
        text = _FACTS.get((name, finding.value))
        if text is None:
            text = {
                "internal_status": "Internal status is outside the supported vocabulary.",
                "provider_outcome": "Provider outcome is outside the supported vocabulary.",
            }.get(name, "Finding outside the supported vocabulary.")
        if name == "provider_outcome" and finding.reason_code == "unavailable":
            text += " The provider was unavailable."
        lines.append(text + _cite(finding.refs))

    lines.extend(["", "Timeline"])
    receipt = by_id["return_receipt"]
    matches = receipt.refs if (receipt.rule_id, receipt.value) == ("F07", "recorded") else ()
    for entry in assessment.timeline:
        lines.append(f"{_time(entry.at)}  {_event(entry, matches)} [{_token(entry.ref)}]")
    coverage = assessment.ingress_coverage
    if isinstance(coverage, IngressCoverage):
        start, end = coverage.requested
        lines.append(
            f"Receipt log, {coverage.completeness} search from {_time(start)} through {_time(end)}."
            + _cite(queries)
        )
        if coverage.completeness == "partial":
            first, last = coverage.covered
            lines.append(
                f"Coverage bounds from {_time(first)} through {_time(last)}." + _cite(queries)
            )
    else:
        lines.append("Receipt log coverage is unknown." + _cite(queries))
    if plan and plan.hypothesis != "none":
        lines.extend(
            ["", "Possible explanation", _HYPOTHESES[plan.hypothesis] + " The cause is unknown."]
        )
    return lines


def _handoff(route: RoutingDecision, plan: AcceptedPlan | None) -> list[str]:
    if route.disposition != "keep_open":
        raise ValueError("invalid disposition")
    teams = (route.primary, route.supporting, *(check.team for check in route.checks))
    if any(team and not re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+)*", team) for team in teams):
        raise ValueError("invalid team")
    owners = " with ".join(filter(None, [route.primary, route.supporting]))
    lines = ["", f"Keep the ticket open ({_token(route.rule_id)})", f"Next checks for {owners}"]
    links = {check: refs for check, _, refs in plan.links} if plan else {}
    for number, check in enumerate(route.checks, 1):
        line = f"{number}. {check.team} - {_CHECKS[check.id]}"
        if check.id in links:
            line += _cite(links[check.id]) or " No supporting record is in scope."
        lines.append(line)
    lines.append("Do not resend the payout or promise a refund.")
    return lines


def render(result: InvestigationResult) -> str:
    scope = result.scope
    lines = [
        f"Synthetic payout {_token(scope.payout_id)}  |  As of {_time(scope.as_of)}",
        f"Run {_token(result.run_id)}  |  revision {scope.fixture_revision}  |  "
        f"rules {_token(scope.rules_version)}  |  policy {_token(scope.policy_version)}",
        f"Stages  |  gathering {result.gathering or 'not started'}  |  explanation {result.explanation_status}",
    ]
    calls = safe_calls(result)
    plan = result.explanation if result.explanation_status == "accepted" else None
    if result.assessment is not None:
        # S06 puts the query first, followed by zero or more receipt IDs.
        # A citation's spelling cannot distinguish the two.
        queries = next(
            (
                call.refs[:1]
                for call in result.safe_call_summary
                if call.tool == "find_webhook_receipts" and not call.error_code
            ),
            (),
        )
        lines.extend(_evidence(result.assessment, plan, queries))
    else:
        lines.append("")
        if result.gathering is None:
            lines.append("Investigation could not start. No financial verdict.")
        elif result.gathering == "identity_unresolved":
            lines.append("The payout attempt could not be identified. No financial verdict.")
        else:
            lines.append("Evidence gathering did not complete. No financial verdict.")
    if result.route is not None:
        lines.extend(_handoff(result.route, plan))
    if calls:
        lines.extend(["", "Reader calls"])
        for call in calls:
            status = f" ({call.error_code})" if call.error_code else ""
            # Downstream observations cannot support facts without admission.
            refs = call.refs if result.assessment or call.tool == "get_payout" else ()
            lines.append(f"{call.tool} {call.queried_id or '[withheld]'}" + _cite(refs) + status)
    return "\n".join(lines)
