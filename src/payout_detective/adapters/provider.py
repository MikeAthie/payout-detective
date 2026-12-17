"""Read raw provider observations for the committed payout attempt."""

from pathlib import Path

from payout_detective.adapters.contracts import (
    ProviderArgs,
    ProviderFixture,
    parse_json,
)
from payout_detective.domain.model import (
    Bounds,
    CaseScope,
    IntervalCoverage,
    LookupResult,
    UnknownCoverage,
)


def _coverage(
    scope: CaseScope, intervals: tuple[Bounds, ...]
) -> IntervalCoverage | UnknownCoverage:
    """v1 has one covered pair. Report the first continuous span, never bridge a gap."""
    requested = (scope.start, scope.as_of)
    covered: Bounds | None = None
    for start, end in sorted(intervals):
        start = max(scope.start, start)
        end = min(scope.as_of, end)
        if start > end:
            continue
        if covered is None:
            covered = (start, end)
        elif start > covered[1]:
            break
        else:
            covered = (covered[0], max(covered[1], end))

    if covered is None:
        return UnknownCoverage(kind="unknown")
    return IntervalCoverage(
        kind="interval",
        requested=requested,
        covered=covered,
        completeness="complete" if covered == requested else "partial",
    )


def get_provider_history(
    provider_payment_id: str,
    *,
    scope: CaseScope,
    path: Path,
    mapped_id: str | None,
) -> LookupResult:
    """Called within the registry's S06 trace transaction, after L1 commits."""
    payment = ProviderArgs(provider_payment_id=provider_payment_id).provider_payment_id
    if mapped_id != payment:
        raise ValueError("provider mapping required")

    # Keep the open here. PermissionError must reach S06 with its original errno.
    fixture = parse_json(ProviderFixture, path.read_bytes())
    if (
        fixture.account != scope.account
        or fixture.environment != scope.environment
        or fixture.revision != scope.fixture_revision
    ):
        raise ValueError("provider source mismatch")
    if not fixture.available and (fixture.records or fixture.intervals):
        raise ValueError("unavailable provider cannot report history")

    missing = fixture.attempt_id != scope.attempt_id or fixture.payment_id != payment
    if missing or not fixture.available:
        return LookupResult(
            schema_version="1",
            source="provider",
            query_ref="PQ1" if missing else "U1",
            queried_id=payment,
            as_of=scope.as_of,
            outcome="not_found" if missing else "unavailable",
            reason_code="provider_not_found" if missing else "provider_unavailable",
            coverage=UnknownCoverage(kind="unknown"),
            records=(),
        )

    return LookupResult(
        schema_version="1",
        source="provider",
        query_ref="PQ1",
        queried_id=payment,
        as_of=scope.as_of,
        outcome="ok",
        reason_code=None,
        coverage=_coverage(scope, fixture.intervals),
        records=tuple(
            row
            for row in fixture.records
            if row.payment_id == payment
            and scope.start <= row.observed_at <= scope.as_of
            and (
                row.occurred_at is None or scope.start <= row.occurred_at <= scope.as_of
            )
        ),
    )
