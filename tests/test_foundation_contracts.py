"""Handwritten v1 payloads. Neither source handlers nor on-disk examples are used."""

import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

START = "2026-12-14T10:00:00Z"
END = "2026-12-16T10:00:00Z"
EVENT = "2026-12-16T09:00:00Z"
PAYMENT = "pid_example"
INTERVAL = dict(kind="interval", completeness="complete", requested=[START, END], covered=[START, END])
SCOPE = dict(account="acct_demo", destination="wh_1", family="payment_status_update")
BASIC = dict(schema_version="1", outcome="ok", as_of=END, reason_code=None)
INTERNAL = dict(
    **BASIC, source="internal", query_ref="LQ1", queried_id="po_1042",
    coverage=dict(kind="point", as_of=END),
    records=[dict(ref="L1", payment_id="po_1042", attempt_id="a_1", status="completed",
                  provider_payment_id=PAYMENT, updated_at=START, observed_at=START)],
)
PROVIDER = dict(
    **BASIC, source="provider", query_ref="PQ1", queried_id=PAYMENT, coverage=INTERVAL,
    records=[dict(ref="P3", payment_id=PAYMENT, status="cancelled", statusDetails="payment_returned",
                  event_id="ev_3", occurred_at=EVENT, observed_at=EVENT)],
)
INGRESS = dict(
    **BASIC, source="ingress", query_ref="WQ1", queried_id=PAYMENT, coverage={**INTERVAL, **SCOPE},
    records=[dict(ref="W1", payment_id=PAYMENT, receipt_id="rc_1", event_id="ev_1",
                  status="payout_completed", statusDetails=None, received_at=START, observed_at=START)],
)


def decode(data):
    from payout_detective.adapters.contracts import parse_json
    from payout_detective.domain.model import LookupResult

    return parse_json(LookupResult, json.dumps(data))


@pytest.mark.parametrize("model,field", [
    ("PayoutArgs", "payout_id"), ("ProviderArgs", "provider_payment_id"),
])
def test_only_one_opaque_argument(model, field):
    from payout_detective.adapters import contracts

    schema = getattr(contracts, model)
    original = {field: "Case-Sensitive/ID"}
    assert schema.model_validate(original).model_dump() == original
    for invalid in ({}, {**original, "as_of": END}, *({field: x} for x in ("", " \t", None, 1, True))):
        with pytest.raises(ValidationError):
            schema.model_validate(invalid)


@pytest.mark.parametrize("time", [
    "2026-12-16T09:00:00", "2026-12-16T10:00:00+01:00", "2026-12-16 09:00:00Z",
    "2026-12-16T09:00Z", "1797408000", 1797408000, "2026-12-16T10:00:01Z",
])
def test_invalid_observation_time(time):
    with pytest.raises(ValidationError):
        decode({**PROVIDER, "records": [dict(PROVIDER["records"][0], observed_at=time)]})


@pytest.mark.parametrize("payload,record_type", [
    (INTERNAL, "PayoutView"), (PROVIDER, "ProviderEvent"), (INGRESS, "WebhookReceipt"),
])
def test_typed_immutable_examples(payload, record_type):
    from payout_detective.adapters.contracts import parse_json

    result = decode(payload)
    assert type(result.records[0]).__name__ == record_type
    assert result.as_of == datetime(2026, 12, 16, 10, tzinfo=UTC)
    assert result.model_dump(mode="json", exclude_unset=True) == payload
    assert parse_json(type(result), result.model_dump_json()) == result
    with pytest.raises(ValidationError):
        result.records[0].status = "other"
    assert isinstance(result.records, tuple)
    assert hash(result) == hash(decode(payload))


@pytest.mark.parametrize("invalid", [
    dict(schema_version=1), dict(schema_version="2"), dict(queried_id="PID_EXAMPLE"),
    dict(source="ingress"), dict(source="untrusted"), dict(query_ref="P3"),
    dict(query_ref=" "), dict(outcome="ambiguous", reason_code="many", records=[]),
    dict(reason_code="outage"), dict(outcome="unavailable", reason_code="unavailable"),
    dict(outcome="not_found", records=[]), dict(extra_field=True),
    dict(coverage=dict(INTERVAL, requested=[END, START])),
    dict(coverage=dict(INTERVAL, covered=[END, START])),
    dict(coverage=dict(INTERVAL, covered=[START, EVENT])),
    dict(coverage=dict(INTERVAL, requested=[START, EVENT], covered=[START, EVENT])),
    dict(coverage=INTERNAL["coverage"]), dict(coverage=INGRESS["coverage"]),
    dict(records=INGRESS["records"]), dict(records=[dict(PROVIDER["records"][0], sequence=True)]),
    dict(records=[dict(PROVIDER["records"][0], sequence="1")]),
    dict(records=[dict(PROVIDER["records"][0], unknown=1)]),
])
def test_reject_inconsistent_lookup(invalid):
    with pytest.raises(ValidationError):
        decode({**PROVIDER, **invalid})


def test_internal_must_resolve_exactly_one_record_at_cutoff():
    for invalid in (dict(records=[]), dict(records=INTERNAL["records"] * 2),
                    dict(coverage=dict(kind="point", as_of=START))):
        with pytest.raises(ValidationError):
            decode({**INTERNAL, **invalid})
    assert not decode(dict(INTERNAL, outcome="ambiguous", reason_code="many", records=[])).records


def test_distinguish_unknown_time_partial_history_empty_search_and_outage():
    row = dict(PROVIDER["records"][0], occurred_at=None)
    partial = dict(INTERVAL, completeness="partial", covered=[START, EVENT])
    event = decode(dict(PROVIDER, records=[row], coverage=partial)).records[0]
    assert event.sequence is event.occurred_at is None
    assert event.statusDetails == "payment_returned"
    empty = decode(dict(INGRESS, records=[]))
    assert empty.coverage.completeness == "complete" and empty.reason_code is None
    outage = decode(dict(PROVIDER, query_ref="U1", outcome="unavailable", reason_code="unavailable",
                         records=[], coverage={"kind": "unknown"}))
    assert outage.outcome == "unavailable" and not outage.records


def test_duplicate_keys_rejected_even_when_nested_and_identical():
    from payout_detective.adapters.contracts import parse_json
    from payout_detective.domain.model import LookupResult

    raw = json.dumps(PROVIDER).replace('"ref":', '"ref":"P3","ref":')
    with pytest.raises(ValueError, match="duplicate"):
        parse_json(LookupResult, raw)


def test_missing_provider_sequence_stays_absent_without_dropping_nullable_fields():
    wire = json.loads(decode(PROVIDER).model_dump_json())
    assert "sequence" not in wire["records"][0]
    assert wire["reason_code"] is None
    sequenced = dict(PROVIDER, records=[dict(PROVIDER["records"][0], sequence=0)])
    assert decode(sequenced).model_dump(mode="json") == sequenced


def test_typed_example_evidence_roundtrip():
    from payout_detective.adapters.contracts import demo_scope, parse_json
    from payout_detective.domain.model import AttemptRef, EvidenceSet

    evidence = EvidenceSet(
        scope=demo_scope("examples"),
        attempt=AttemptRef(attempt_id="a_1", provider_payment_id=PAYMENT),
        internal=decode(INTERNAL), provider=decode(PROVIDER), ingress=decode(INGRESS),
    )
    assert parse_json(EvidenceSet, evidence.model_dump_json()) == evidence
