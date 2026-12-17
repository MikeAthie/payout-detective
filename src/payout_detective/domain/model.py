"""Immutable v1 evidence, run and decision values shared across the package."""

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal, NewType, Self

from pydantic import (
    AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator,
)


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


NonBlank = StringConstraints(pattern=r"\S")
Text = Annotated[str, NonBlank]
PayoutId = NewType("PayoutId", str)
ProviderPaymentId = NewType("ProviderPaymentId", str)
AttemptId = NewType("AttemptId", str)
RunId = NewType("RunId", str)
MerchantId = NewType("MerchantId", str)

Source = Literal["internal", "provider", "ingress"]
Outcome = Literal["ok", "unavailable", "not_found", "ambiguous"]
Gathering = Literal["complete", "identity_unresolved", "incomplete", "invalid"]
ExplanationStatus = Literal["accepted", "rejected", "failed", "skipped"]
Revision = Literal["A", "B", "C", "D", "E", "F"]


def _utc(value: object) -> datetime:
    # Require an explicit offset and seconds. Do not interpret numeric epochs.
    if isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)",
        value,
    ):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("expected an RFC 3339 UTC instant")
    return value


Instant = Annotated[datetime, BeforeValidator(_utc)]


def _ordered(pair: tuple[datetime, datetime]) -> tuple[datetime, datetime]:
    if pair[0] > pair[1]:
        raise ValueError("reversed interval")
    return pair


Bounds = Annotated[tuple[Instant, Instant], AfterValidator(_ordered)]


class CaseScope(FrozenModel):
    run_id: Annotated[RunId, NonBlank]
    scope_id: Text
    merchant_id: Annotated[MerchantId, NonBlank]
    environment: Text
    account: Text
    payout_id: Annotated[PayoutId, NonBlank]
    attempt_id: Annotated[AttemptId, NonBlank]
    destination: Text
    family: Text
    start: Instant
    as_of: Instant
    fixture_revision: Revision
    rules_version: Text = "1"
    policy_version: Text = "1"

    @model_validator(mode="after")
    def ordered_window(self) -> Self:
        _ordered((self.start, self.as_of))
        return self


class ReaderManifest(FrozenModel):
    scope: CaseScope
    fixture_root: Path
    trace_dir: Path


class AttemptRef(FrozenModel):
    attempt_id: Annotated[AttemptId, NonBlank]
    provider_payment_id: Annotated[ProviderPaymentId, NonBlank]


class PayoutView(AttemptRef):
    ref: Text
    payment_id: Annotated[PayoutId, NonBlank]
    status: Text
    updated_at: Instant
    observed_at: Instant


class ProviderEvent(FrozenModel):
    ref: Text
    payment_id: Annotated[ProviderPaymentId, NonBlank]
    event_id: Text
    status: Text
    statusDetails: Text | None
    occurred_at: Instant | None
    observed_at: Instant
    sequence: int | None = Field(default=None, exclude_if=lambda value: value is None)


class WebhookReceipt(FrozenModel):
    ref: Text
    payment_id: Annotated[ProviderPaymentId, NonBlank]
    receipt_id: Text
    event_id: Text | None
    status: Text
    statusDetails: Text | None
    received_at: Instant
    observed_at: Instant


class UnknownCoverage(FrozenModel):
    kind: Literal["unknown"]


class PointCoverage(FrozenModel):
    kind: Literal["point"]
    as_of: Instant


class IntervalCoverage(FrozenModel):
    kind: Literal["interval"]
    completeness: Literal["complete", "partial"]
    requested: Bounds
    covered: Bounds

    @model_validator(mode="after")
    def check_coverage(self) -> Self:
        if self.covered[0] < self.requested[0] or self.covered[1] > self.requested[1]:
            raise ValueError("coverage outside the requested window")
        if self.completeness == "complete" and self.covered != self.requested:
            raise ValueError("incomplete window")
        return self


class IngressCoverage(IntervalCoverage):
    account: Text
    destination: Text
    family: Text


Coverage = PointCoverage | IngressCoverage | IntervalCoverage | UnknownCoverage
Observation = PayoutView | ProviderEvent | WebhookReceipt


class LookupResult(FrozenModel):
    schema_version: Literal["1"]
    source: Source
    query_ref: Text
    queried_id: Text
    as_of: Instant
    outcome: Outcome
    reason_code: Text | None
    coverage: Coverage
    records: tuple[Observation, ...]

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if self.outcome == "ambiguous" and self.source != "internal":
            raise ValueError("only an internal lookup can be ambiguous")
        if self.outcome != "ok":
            if self.records or self.reason_code is None:
                raise ValueError("non-success requires a reason and no records")
        elif self.reason_code is not None:
            raise ValueError("success cannot have a reason code")
        elif self.source == "internal" and len(self.records) != 1:
            raise ValueError("one internal mapping required")

        record_type, coverage_type, clock = {
            "internal": (PayoutView, PointCoverage, "updated_at"),
            "provider": (ProviderEvent, IntervalCoverage, "occurred_at"),
            "ingress": (WebhookReceipt, IngressCoverage, "received_at"),
        }[self.source]
        if isinstance(self.coverage, UnknownCoverage):
            if self.source == "internal" and self.outcome == "ok":
                raise ValueError("internal success requires point coverage")
        elif type(self.coverage) is not coverage_type:
            raise ValueError("wrong coverage for source")
        elif isinstance(self.coverage, PointCoverage):
            if self.coverage.as_of != self.as_of:
                raise ValueError("wrong point cutoff")
        elif self.coverage.requested[1] != self.as_of:
            raise ValueError("wrong interval cutoff")

        for record in self.records:
            if type(record) is not record_type or record.payment_id != self.queried_id:
                raise ValueError("wrong record type or payment")
            if record.ref == self.query_ref:
                raise ValueError("query and observation must have distinct references")
            when = getattr(record, clock)
            if record.observed_at > self.as_of or (when is not None and when > self.as_of):
                raise ValueError("observation after cutoff")
        return self


class EvidenceSet(FrozenModel):
    scope: CaseScope
    attempt: AttemptRef
    internal: LookupResult
    provider: LookupResult
    ingress: LookupResult


class Session(FrozenModel):
    workspace: Path
    config: Path
    deadline: float
    run_id: Annotated[RunId, NonBlank]


class RunRequest(FrozenModel):
    scope: CaseScope
    gather_session: Session
    explain_session: Session


class TurnReceipt(FrozenModel):
    run_id: Annotated[RunId, NonBlank]
    process_ok: bool
    envelope_ok: bool
    acknowledgment: str | None
    shutdown_confirmed: bool = True
    diagnostics: tuple[Text, ...] = ()


class CallRecord(FrozenModel):
    run_id: Annotated[RunId, NonBlank]
    scope_id: Text
    fixture_revision: Revision
    call_id: Text
    sequence: Annotated[int, Field(ge=1)]
    tool: Text
    arguments_json: Text
    started_at: Instant
    status: Literal["pending", "ok", "error"]
    retrieved_at: Instant | None = None
    result: LookupResult | None = None
    error_code: Text | None = None


class SafeCall(FrozenModel):
    tool: Text
    queried_id: Text | None
    refs: tuple[Text, ...] = ()
    error_code: Text | None = None


class GatherResult(FrozenModel):
    gathering: Gathering
    evidence: EvidenceSet | None = None
    safe_call_summary: tuple[SafeCall, ...] = ()
    diagnostics: tuple[Text, ...] = ()


class TimelineEntry(FrozenModel):
    source: Source
    ref: Text
    at: Instant | None
    status: Text
    statusDetails: Text | None = None


class Finding(FrozenModel):
    id: Text
    value: Text
    reason_code: Text
    rule_id: Text
    refs: tuple[Text, ...]


class FinancialAssessment(FrozenModel):
    scope: CaseScope
    rules_version: Text
    timeline: tuple[TimelineEntry, ...]
    findings: tuple[Finding, ...]
    ingress_coverage: IngressCoverage | UnknownCoverage


class Check(FrozenModel):
    id: Text
    team: Text


class RoutingDecision(FrozenModel):
    policy_version: Text
    rule_id: Text
    disposition: Text
    primary: Text
    supporting: Text | None
    checks: tuple[Check, ...]


class ExplanationInput(FrozenModel):
    turn_token: Text
    assessment: FinancialAssessment
    route: RoutingDecision
    reference_index: tuple[Text, ...]


Link = tuple[Text, Text, tuple[Text, ...]]


class ExplanationPlan(FrozenModel):
    """Untrusted. No candidate can substitute for a validated AcceptedPlan."""

    turn_token: Text
    emphasis: tuple[Text, ...]
    hypothesis: Text
    links: tuple[Link, ...]


class AcceptedPlan(FrozenModel):
    emphasis: tuple[Text, ...]
    hypothesis: Literal["none", "missed_update_possible", "processing_delay_possible"]
    links: tuple[Link, ...]


class Rejection(FrozenModel):
    reason_code: Text


class InvestigationResult(FrozenModel):
    run_id: Annotated[RunId, NonBlank]
    scope: CaseScope
    gathering: Gathering | None
    assessment: FinancialAssessment | None
    route: RoutingDecision | None
    explanation_status: ExplanationStatus
    explanation: AcceptedPlan | None = None
    diagnostics: tuple[Text, ...] = ()
    safe_call_summary: tuple[SafeCall, ...] = ()
    exit_code: Literal[0, 2, 3, 4, 5]
