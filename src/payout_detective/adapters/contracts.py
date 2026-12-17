"""Process boundaries and independent synthetic source schemas. No file I/O."""

import json
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel

from payout_detective.domain.model import (
    AttemptId, Bounds, CaseScope, FrozenModel, Instant, MerchantId,
    NonBlank, PayoutId, PayoutView, ProviderEvent, ProviderPaymentId, Revision,
    RunId, Text, WebhookReceipt,
)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _reject_constant(value: str) -> None:
    raise ValueError("non-finite JSON number")


def check_json(raw: str | bytes) -> None:
    json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)


def parse_json[T: BaseModel](model: type[T], raw: str | bytes) -> T:
    """Check keys at every level before strict JSON-mode datetime/tuple validation."""
    check_json(raw)
    return model.model_validate_json(raw)


class PayoutArgs(FrozenModel):
    payout_id: Annotated[PayoutId, NonBlank]


class ProviderArgs(FrozenModel):
    provider_payment_id: Annotated[ProviderPaymentId, NonBlank]


class _Fixture(FrozenModel):
    revision: Revision
    environment: Text
    account: Text
    available: bool


class UnmappedPayout(FrozenModel):
    """Internal fixture row before assignment. Never a successful wire observation."""

    ref: Text
    payment_id: Annotated[PayoutId, NonBlank]
    attempt_id: Annotated[AttemptId, NonBlank]
    provider_payment_id: None
    status: Text
    updated_at: Instant
    observed_at: Instant


class InternalFixture(_Fixture):
    source: Literal["internal"]
    merchant_id: Annotated[MerchantId, NonBlank]
    records: tuple[PayoutView | UnmappedPayout, ...]


class ProviderFixture(_Fixture):
    source: Literal["provider"]
    attempt_id: Annotated[AttemptId, NonBlank]
    payment_id: Annotated[ProviderPaymentId, NonBlank]
    intervals: tuple[Bounds, ...]
    records: tuple[ProviderEvent, ...]


class IngressRow(WebhookReceipt):
    account: Text
    destination: Text
    family: Text


class IngressFixture(_Fixture):
    source: Literal["ingress"]
    destination: Text
    family: Text
    intervals: tuple[Bounds, ...]
    records: tuple[IngressRow, ...]


def demo_scope(run_id: str, revision: Revision = "A", payout_id: str = "po_1042") -> CaseScope:
    """Bind trusted synthetic metadata only. Never resolve a mapping here."""
    hour, minute = (8, 45) if revision == "C" else (10, 0)
    return CaseScope(
        run_id=RunId(run_id), scope_id="demo", merchant_id=MerchantId("m_demo"),
        environment="sandbox", account="acct_demo", payout_id=PayoutId(payout_id),
        attempt_id=AttemptId("a_1"), destination="wh_1", family="payment_status_update",
        start=datetime(2026, 12, 14, 10, tzinfo=UTC),
        as_of=datetime(2026, 12, 16, hour, minute, tzinfo=UTC),
        fixture_revision=revision,
    )
