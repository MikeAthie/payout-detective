"""Resolve an internal payout at the trusted cutoff. The trace owns publication."""

from pathlib import Path

from payout_detective.adapters.contracts import (
    InternalFixture,
    UnmappedPayout,
    parse_json,
)
from payout_detective.domain.model import (
    CaseScope,
    LookupResult,
    Outcome,
    PayoutId,
    PayoutView,
    PointCoverage,
    UnknownCoverage,
)


def _resolve(
    fixture: InternalFixture, scope: CaseScope
) -> tuple[Outcome, tuple[PayoutView, ...]]:
    if not fixture.available:
        if fixture.records:
            raise ValueError("unavailable internal fixture contains records")
        return "unavailable", ()

    versions: dict[str, PayoutView | UnmappedPayout] = {}
    for row in fixture.records:
        if row.payment_id != scope.payout_id:
            continue
        if row.updated_at > scope.as_of or row.observed_at > scope.as_of:
            continue
        if row.ref == "LQ1" or (row.ref in versions and versions[row.ref] != row):
            raise ValueError("conflicting internal reference")
        versions[row.ref] = row

    # A newer update can change the status, never resolve competing identities.
    mappings = {
        (row.attempt_id, row.provider_payment_id)
        for row in versions.values()
        if isinstance(row, PayoutView)
    }
    if len(mappings) > 1:
        return "ambiguous", ()

    # Keep unassigned versions here so that an older ID cannot reappear.
    permitted = [row for row in versions.values() if row.attempt_id == scope.attempt_id]
    if not permitted:
        return "not_found", ()

    current = max(permitted, key=lambda row: (row.updated_at, row.observed_at, row.ref))
    for row in permitted:
        if row.updated_at == current.updated_at and (
            row.status != current.status
            or row.provider_payment_id != current.provider_payment_id
        ):
            raise ValueError("conflicting internal versions")
    if isinstance(current, UnmappedPayout):
        return "not_found", ()
    return "ok", (current,)


def get_payout(payout_id: PayoutId, *, scope: CaseScope, path: Path) -> LookupResult:
    """Read only the bound internal snapshot, without granting downstream access."""
    if not isinstance(payout_id, str) or payout_id != scope.payout_id:
        raise ValueError("payout outside scope")

    try:
        fixture = parse_json(InternalFixture, path.read_bytes())
    except ValueError:
        # Validation diagnostics can include raw values from private candidates.
        raise ValueError("invalid internal fixture") from None
    if (
        fixture.revision != scope.fixture_revision
        or fixture.environment != scope.environment
        or fixture.merchant_id != scope.merchant_id
        or fixture.account != scope.account
    ):
        raise ValueError("internal fixture outside scope")

    outcome, records = _resolve(fixture, scope)
    return LookupResult(
        schema_version="1",
        source="internal",
        query_ref="LQ1",
        queried_id=payout_id,
        as_of=scope.as_of,
        outcome=outcome,
        reason_code=None if outcome == "ok" else f"internal_{outcome}",
        coverage=(
            PointCoverage(kind="point", as_of=scope.as_of)
            if outcome == "ok"
            else UnknownCoverage(kind="unknown")
        ),
        records=records,
    )
