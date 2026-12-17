"""Host ports. No coordinator dependency on a reader or a fixture file."""

from collections.abc import Callable
from typing import Any, Protocol

from payout_detective.domain.model import (
    CallRecord, ExplanationInput, ExplanationPlan, LookupResult, PayoutId, ProviderPaymentId,
    Rejection, RunId, Session, TurnReceipt,
)


class TurnError(RuntimeError):
    """Runtime failure. The code must be a safe diagnostic, never model output."""

    def __init__(self, code: str, shutdown_confirmed: bool = True) -> None:
        super().__init__(code)
        self.code = code
        self.shutdown_confirmed = shutdown_confirmed


class AgentRunner(Protocol):
    def gather(self, payout_id: PayoutId, session: Session) -> TurnReceipt: ...

    def explain(
        self, explanation_input: ExplanationInput, session: Session,
    ) -> ExplanationPlan | Rejection: ...


class EvidenceTrace(Protocol):
    def seal(self, run_id: RunId) -> tuple[CallRecord, ...]: ...


class TraceWriter(Protocol):
    @property
    def provider_payment_id(self) -> ProviderPaymentId | None: ...

    def execute(
        self, tool: str, arguments: dict[str, Any], read: Callable[[], LookupResult],
    ) -> LookupResult:
        """Record entry before read. Commit the exact result before releasing the mapping."""
        ...
