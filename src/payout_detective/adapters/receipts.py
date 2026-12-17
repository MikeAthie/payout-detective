"""Read the scoped ingress log without consulting provider history."""

from pathlib import Path

from payout_detective.adapters.contracts import IngressFixture, ProviderArgs, parse_json
from payout_detective.domain.model import (
    Bounds,
    CaseScope,
    IngressCoverage,
    LookupResult,
    ProviderPaymentId,
    UnknownCoverage,
    WebhookReceipt,
)


def _coverage(
    scope: CaseScope, intervals: tuple[Bounds, ...]
) -> IngressCoverage | UnknownCoverage:
    """Report only continuous coverage representable by the single v1 interval."""
    requested = (scope.start, scope.as_of)
    covered: Bounds | None = None
    for start, end in sorted(intervals):
        start, end = max(start, scope.start), min(end, scope.as_of)
        if start > end:
            continue
        if covered is None:
            covered = (start, end)
        elif start > covered[1]:
            return UnknownCoverage(kind="unknown")
        else:
            covered = (covered[0], max(covered[1], end))

    if covered is None:
        return UnknownCoverage(kind="unknown")
    return IngressCoverage(
        kind="interval",
        account=scope.account,
        destination=scope.destination,
        family=scope.family,
        requested=requested,
        covered=covered,
        completeness="complete" if covered == requested else "partial",
    )


def _read_log(scope: CaseScope, path: Path) -> IngressFixture:
    raw = path.read_bytes()
    try:
        log = parse_json(IngressFixture, raw)
    except ValueError:
        # Schema errors can contain values from receipts outside this stream.
        raise ValueError("invalid ingress fixture") from None
    if (
        log.revision != scope.fixture_revision
        or log.environment != scope.environment
        or log.account != scope.account
        or log.destination != scope.destination
        or log.family != scope.family
    ):
        raise ValueError("ingress log outside the requested scope")
    if not log.available and (log.records or log.intervals):
        raise ValueError("unavailable ingress cannot report receipts or coverage")
    return log


def find_webhook_receipts(
    provider_payment_id: ProviderPaymentId,
    *,
    scope: CaseScope,
    path: Path,
    mapped_id: str | None,
) -> LookupResult:
    """Search the committed payment's stream through the inclusive cutoff."""
    payment = ProviderArgs(provider_payment_id=provider_payment_id).provider_payment_id
    if mapped_id != payment:
        raise ValueError("expected the committed provider payment ID")

    log = _read_log(scope, path)
    # Intervals describe search completeness. A positive receipt stands on its own.
    records = tuple(
        WebhookReceipt(**row.model_dump(exclude={"account", "destination", "family"}))
        for row in log.records
        if row.payment_id == payment
        and row.account == scope.account
        and row.destination == scope.destination
        and row.family == scope.family
        and scope.start <= row.received_at <= scope.as_of
        and row.observed_at <= scope.as_of
    )
    return LookupResult(
        schema_version="1",
        source="ingress",
        query_ref="WQ1",
        queried_id=payment,
        as_of=scope.as_of,
        outcome="ok" if log.available else "unavailable",
        reason_code=None if log.available else "ingress_unavailable",
        coverage=_coverage(scope, log.intervals),
        records=records,
    )
