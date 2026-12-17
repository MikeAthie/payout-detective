"""Validate one untrusted, structurally decoded explanation against this run."""

from pydantic import ValidationError

from payout_detective.domain.model import (
    AcceptedPlan,
    ExplanationInput,
    ExplanationPlan,
    Finding,
    Link,
    Rejection,
)


def _supports(check: str, finding: Finding) -> bool:
    """Check the meaning of the link even if its citations are real."""
    if not finding.refs:
        return (
            check == "verify_recredit"
            and finding.id == "merchant_recredit"
            and finding.rule_id == "F10"
            and finding.value == "unverified"
            and finding.reason_code == "outside_scope"
        )
    match check, finding.id, finding.rule_id, finding.value:
        case "verify_return", "provider_outcome", "F04", "returned":
            return True
        case "compare_delivery", "return_receipt", "F08", "no_match_in_window":
            return True
        case "inspect_coverage", "return_receipt", "F09", "unverified":
            return True
        case "trace_processing", "return_receipt", "F07", "recorded":
            return True
        case "recheck_provider", "provider_outcome", "F03", "failed":
            return True
        case "recheck_provider", "provider_outcome", "F05", "unverified":
            return finding.reason_code == "unavailable"
        case "review_evidence", "provider_outcome", "F05", "unverified":
            return finding.reason_code != "unavailable"
        case "review_evidence", "provider_outcome", "F02", "sent":
            return True
        case "review_evidence", "provider_outcome", "F04", "returned":
            return True
        case _:
            return False


def _allowed_hypothesis(choice: str, findings: dict[str, Finding]) -> bool:
    if choice == "none":
        return True
    mismatch = findings.get("status_mismatch")
    receipt = findings.get("return_receipt")
    if not mismatch or not mismatch.refs or not receipt:
        return False
    if (mismatch.rule_id, mismatch.value) != ("F06", "confirmed"):
        return False
    if choice == "missed_update_possible":
        return _supports("compare_delivery", receipt)
    if choice == "processing_delay_possible":
        return _supports("trace_processing", receipt)
    return False


def _ordered_links(
    plan: ExplanationPlan,
    context: ExplanationInput,
    findings: dict[str, Finding],
) -> tuple[Link, ...] | None:
    checks = context.route.checks
    expected = {check.id for check in checks}
    submitted = {check: (name, refs) for check, name, refs in plan.links}
    if not checks or len(expected) != len(checks):
        return None
    if len(submitted) != len(plan.links) or submitted.keys() != expected:
        return None

    # The route and the assessment own both orders. Never forward candidate refs.
    links: list[Link] = []
    for check in checks:
        name, refs = submitted[check.id]
        finding = findings.get(name)
        if finding is None or not _supports(check.id, finding):
            return None
        if len(refs) != len(finding.refs) or set(refs) != set(finding.refs):
            return None
        links.append((check.id, finding.id, finding.refs))
    return tuple(links)


def _checked_index(context: ExplanationInput) -> set[str] | None:
    raw = context.reference_index
    if type(raw) is not tuple or any(type(ref) is not str or not ref.strip() for ref in raw):
        return None
    index = set(raw)
    if len(index) != len(raw):
        return None

    # Queries are distinct from observations. Only the findings name specific
    # queries, so don't infer missing query IDs from a prefix, count or position.
    observations = {entry.ref for entry in context.assessment.timeline}
    for finding in context.assessment.findings:
        if finding.rule_id in {"F01", "F02", "F03", "F04", "F07"}:
            observations.update(finding.refs)
    # Every observation must resolve and a record-only index cannot cover a search.
    if not observations < index:
        return None
    return index


def validate_plan(
    plan: ExplanationPlan,
    explanation_input: ExplanationInput,
) -> AcceptedPlan | Rejection:
    """Accept every structured choice together or return one fixed diagnostic."""
    if explanation_input.route.rule_id not in {"R03", "R04", "R05"}:
        return Rejection(reason_code="invalid_plan")

    # An adapter may have copied a model with unvalidated fields. Recheck all
    # attributes, including extras that a schema-based dump could omit.
    if type(plan) is not ExplanationPlan:
        return Rejection(reason_code="invalid_plan")
    try:
        plan = ExplanationPlan.model_validate(vars(plan))
    except ValidationError:
        return Rejection(reason_code="invalid_plan")
    if plan.turn_token != explanation_input.turn_token:
        return Rejection(reason_code="stale_token")

    index = _checked_index(explanation_input)
    if index is None:
        return Rejection(reason_code="wrong_evidence")
    findings: dict[str, Finding] = {}
    for finding in explanation_input.assessment.findings:
        refs = set(finding.refs)
        if finding.id in findings or len(refs) != len(finding.refs) or not refs <= index:
            return Rejection(reason_code="wrong_evidence")
        findings[finding.id] = finding

    emphasis = set(plan.emphasis)
    if len(emphasis) != len(plan.emphasis) or not emphasis.issubset(findings):
        return Rejection(reason_code="invalid_emphasis")
    if not _allowed_hypothesis(plan.hypothesis, findings):
        return Rejection(reason_code="unsupported_hypothesis")
    links = _ordered_links(plan, explanation_input, findings)
    if links is None:
        return Rejection(reason_code="wrong_evidence")

    return AcceptedPlan(emphasis=plan.emphasis, hypothesis=plan.hypothesis, links=links)
