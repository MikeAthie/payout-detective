"""Synthetic corpus and shared source schemas only. No runtime fixture loader."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.parametrize("revision", list("ABCDEF"))
def test_fixture_contract(revision):
    from payout_detective.adapters.contracts import (
        IngressFixture, InternalFixture, ProviderFixture, demo_scope, parse_json,
    )

    scope = demo_scope("test", revision)
    assert scope.as_of.strftime("%H:%M") == ("08:45" if revision == "C" else "10:00")
    assert scope.start.isoformat() == "2026-12-14T10:00:00+00:00"

    def example(source, model):
        data = (ROOT / source / f"{revision}.json").read_bytes()
        result = parse_json(model, data)
        assert result.revision == revision and result.source == source
        assert result.account == scope.account and result.environment == scope.environment
        if source != "provider":
            assert b'"P3"' not in data and b'"PQ1"' not in data
        assert b'"expected"' not in data and b'"verdict"' not in data
        return result

    internal = example("internal", InternalFixture)
    provider = example("provider", ProviderFixture)
    ingress = example("ingress", IngressFixture)
    (view,) = internal.records
    assert internal.merchant_id == scope.merchant_id
    assert (view.ref, view.status, view.payment_id) == ("L1", "completed", "po_1042")
    assert view.attempt_id == scope.attempt_id == provider.attempt_id
    assert view.provider_payment_id == provider.payment_id
    assert (provider.payment_id != "pid_7K2M") == (revision == "F")
    assert all(r.payment_id == provider.payment_id for r in provider.records + ingress.records)
    assert view.updated_at == view.observed_at
    assert view.updated_at.isoformat() == "2026-12-14T10:00:03+00:00"
    if revision == "B":
        assert not provider.available and provider.records == provider.intervals == ()
    else:
        assert provider.available
        assert [(r.ref, r.status, r.statusDetails) for r in provider.records] == [
            ("P1", "payout_completed", None), ("P2", "failed", None),
            ("P3", "cancelled", "payment_returned"),
        ]
        assert [r.occurred_at.strftime("%d %H:%M") for r in provider.records] == [
            "14 10:00", "16 08:30", "16 09:00",
        ]
        assert all(r.occurred_at == r.observed_at for r in provider.records)
        assert provider.intervals == ((scope.start, demo_scope("base").as_of),)
    assert ingress.available and ingress.intervals[0][0] == scope.start
    assert ingress.intervals[0][1].strftime("%H:%M") == ("08:59" if revision == "D" else "10:00")
    assert tuple(r.ref for r in ingress.records) == (("W1", "W2") if revision == "E" else ("W1",))
    assert ingress.records[0].received_at.isoformat() == "2026-12-14T10:00:02+00:00"
    for row in ingress.records:
        assert row.received_at == row.observed_at
        assert (row.account, row.destination, row.family) == (scope.account, scope.destination, scope.family)
    if revision == "E":
        w2 = ingress.records[1]
        assert w2.received_at.strftime("%H:%M") == "09:01"
        assert (w2.event_id, w2.status, w2.statusDetails) == (
            provider.records[-1].event_id, "cancelled", "payment_returned",
        )


def test_unmapped_payout_is_fixture_only():
    import json

    from pydantic import ValidationError

    from payout_detective.adapters.contracts import InternalFixture, parse_json
    from payout_detective.domain.model import PayoutView

    data = json.loads((ROOT / "internal" / "A.json").read_bytes())
    mapped = data["records"][0]
    unmapped = dict(mapped, provider_payment_id=None)
    data["records"].append(unmapped)
    result = parse_json(InternalFixture, json.dumps(data))
    assert type(result.records[0]) is PayoutView
    assert result.records[1].provider_payment_id is None
    assert not isinstance(result.records[1], PayoutView)
    with pytest.raises(ValidationError):
        parse_json(PayoutView, json.dumps(unmapped))
    for invalid in ("", " ", 0, False):
        with pytest.raises(ValidationError):
            parse_json(InternalFixture, json.dumps(dict(data, records=[dict(unmapped, provider_payment_id=invalid)])))
    del unmapped["provider_payment_id"]
    with pytest.raises(ValidationError):
        parse_json(InternalFixture, json.dumps(data))


def test_fixture_bytes_are_stable_across_checkouts():
    for source in ("internal", "ingress", "provider"):
        for case in "ABCDEF":
            data = (ROOT / source / f"{case}.json").read_bytes()
            assert b"\r" not in data and data.endswith(b"\n")
