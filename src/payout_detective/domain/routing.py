"""Read-only operational handoffs under routing policy v1."""

from payout_detective.domain.model import (
    Check,
    FinancialAssessment,
    Finding,
    Gathering,
    RoutingDecision,
)

_VERSION = "1"
_SUPPORT = "Support"
_OPERATIONS = "Payments Operations"
_ENGINEERING = "Engineering"


def _engineering_check(receipt: Finding) -> str:
    match receipt.rule_id, receipt.value:
        case "F07", "recorded":
            return "trace_processing"
        case "F08", "no_match_in_window":
            return "compare_delivery"
        case "F09", "unverified":
            return "inspect_coverage"
        case _:
            raise ValueError("invalid return receipt finding")


def _single(rule: str, team: str, check: str) -> RoutingDecision:
    return RoutingDecision(
        policy_version=_VERSION,
        rule_id=rule,
        disposition="keep_open",
        primary=team,
        supporting=None,
        checks=(Check(id=check, team=team),),
    )


def _route_complete(assessment: FinancialAssessment) -> RoutingDecision:
    findings = {f.id: f for f in assessment.findings}
    required = {
        "internal_status", "provider_outcome", "status_mismatch",
        "return_receipt", "beneficiary_credit", "merchant_recredit",
    }
    if len(findings) != len(assessment.findings) or findings.keys() != required:
        raise ValueError("invalid financial finding set")

    mismatch = findings["status_mismatch"]
    if (mismatch.rule_id, mismatch.value) == ("F06", "confirmed"):
        last = _engineering_check(findings["return_receipt"])
        return RoutingDecision(
            policy_version=_VERSION,
            rule_id="R03",
            disposition="keep_open",
            primary=_OPERATIONS,
            supporting=_ENGINEERING,
            checks=(
                Check(id="verify_return", team=_OPERATIONS),
                Check(id="verify_recredit", team=_OPERATIONS),
                Check(id=last, team=_ENGINEERING),
            ),
        )

    if (mismatch.rule_id, mismatch.value) != ("F06", "unestablished"):
        raise ValueError("invalid mismatch finding")

    provider = findings["provider_outcome"]
    outcome = provider.rule_id, provider.value
    if outcome == ("F03", "failed") or (
        outcome == ("F05", "unverified") and provider.reason_code == "unavailable"
    ):
        return _single("R04", _OPERATIONS, "recheck_provider")
    if outcome in (("F02", "sent"), ("F04", "returned"), ("F05", "unverified")):
        return _single("R05", _SUPPORT, "review_evidence")
    raise ValueError("invalid provider outcome")


def route(
    gathering: Gathering,
    assessment_or_none: FinancialAssessment | None,
    policy_version: str,
) -> RoutingDecision:
    """Return a fixed handoff, or raise ValueError for invalid coordinator inputs."""
    if policy_version != _VERSION:
        raise ValueError("unsupported routing policy")
    if gathering == "complete":
        if not isinstance(assessment_or_none, FinancialAssessment):
            raise ValueError("complete gathering requires a financial assessment")
        if assessment_or_none.scope.policy_version != policy_version:
            raise ValueError("mismatched routing policy")
        return _route_complete(assessment_or_none)

    if assessment_or_none is not None:
        raise ValueError("unexpected financial assessment")
    if gathering == "identity_unresolved":
        return _single("R01", _SUPPORT, "clarify_attempt")
    if gathering in ("incomplete", "invalid"):
        return _single("R02", _SUPPORT, "manual_review")
    raise ValueError("unsupported gathering status")
