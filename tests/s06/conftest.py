"""Handwritten observations. No fixture preloading or dependencies on S03–S05."""

from datetime import UTC, datetime

import pytest


@pytest.fixture
def scope():
    from payout_detective.adapters.contracts import demo_scope

    return demo_scope("run_s06")


@pytest.fixture
def done(scope):
    from payout_detective.domain.model import TurnReceipt

    return TurnReceipt(
        run_id=scope.run_id, process_ok=True, envelope_ok=True, acknowledgment="DONE"
    )


@pytest.fixture
def answers(scope):
    from payout_detective.domain.model import (
        IngressCoverage,
        IntervalCoverage,
        LookupResult,
        PayoutView,
        PointCoverage,
        ProviderEvent,
        WebhookReceipt,
    )

    updated = datetime(2026, 12, 14, 10, 0, 3, tzinfo=UTC)
    received = datetime(2026, 12, 14, 10, 0, 2, tzinfo=UTC)
    returned = datetime(2026, 12, 16, 9, tzinfo=UTC)
    external = "pid_rotated"
    ok = dict(schema_version="1", as_of=scope.as_of, outcome="ok", reason_code=None)
    span = dict(
        kind="interval",
        completeness="complete",
        requested=(scope.start, scope.as_of),
        covered=(scope.start, scope.as_of),
    )
    internal = LookupResult(
        **ok,
        source="internal",
        query_ref="LQ1",
        queried_id="po_1042",
        coverage=PointCoverage(kind="point", as_of=scope.as_of),
        records=(
            PayoutView(
                ref="L1",
                payment_id="po_1042",
                attempt_id="a_1",
                provider_payment_id=external,
                status="completed",
                updated_at=updated,
                observed_at=updated,
            ),
        ),
    )
    provider = LookupResult(
        **ok,
        source="provider",
        query_ref="PQ1",
        queried_id=external,
        coverage=IntervalCoverage(**span),
        records=(
            ProviderEvent(
                ref="P3",
                payment_id=external,
                event_id="ev_3",
                status="cancelled",
                statusDetails="payment_returned",
                occurred_at=returned,
                observed_at=returned,
            ),
        ),
    )
    ingress = LookupResult(
        **ok,
        source="ingress",
        query_ref="WQ1",
        queried_id=external,
        coverage=IngressCoverage(
            **span,
            account="acct_demo",
            destination="wh_1",
            family="payment_status_update",
        ),
        records=(
            WebhookReceipt(
                ref="W1",
                payment_id=external,
                receipt_id="rc_1",
                event_id="ev_1",
                status="payout_completed",
                statusDetails=None,
                received_at=received,
                observed_at=received,
            ),
        ),
    )
    return internal, provider, ingress


@pytest.fixture
def calls(scope, answers):
    from payout_detective.domain.model import CallRecord

    # Deliberately after the historical cutoff. Retrieval is an execution timestamp.
    return tuple(
        CallRecord(
            run_id=scope.run_id,
            scope_id=scope.scope_id,
            fixture_revision="A",
            call_id=f"c_{index}",
            sequence=index,
            tool=tool,
            arguments_json=arguments,
            started_at=datetime(2026, 12, 17, 0, index, tzinfo=UTC),
            retrieved_at=datetime(2026, 12, 17, 0, index, 1, tzinfo=UTC),
            status="ok",
            result=result,
        )
        for index, (tool, arguments, result) in enumerate(
            (
                ("get_payout", '{"payout_id":"po_1042"}', answers[0]),
                (
                    "get_provider_history",
                    '{"provider_payment_id":"pid_rotated"}',
                    answers[1],
                ),
                (
                    "find_webhook_receipts",
                    '{"provider_payment_id":"pid_rotated"}',
                    answers[2],
                ),
            ),
            1,
        )
    )
