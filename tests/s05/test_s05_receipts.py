"""Synthetic ingress searches through the public S05 reader boundary."""

import json
from datetime import datetime

import pytest

from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.receipts import find_webhook_receipts
from payout_detective.domain.model import WebhookReceipt

PAYMENT = "pid_7K2M"
START = "2026-12-14T10:00:00Z"
END = "2026-12-16T10:00:00Z"
BEFORE = "2026-12-14T09:59:59Z"
EARLY = "2026-12-16T08:45:00Z"
STOP = "2026-12-16T08:59:00Z"
RETURN = "2026-12-16T09:01:00Z"
AFTER = "2026-12-16T10:00:01Z"
STREAM = {
    "account": "acct_demo",
    "destination": "wh_1",
    "family": "payment_status_update",
}
W1 = {
    "ref": "W1",
    "payment_id": PAYMENT,
    "receipt_id": "rc_1",
    "event_id": "ev_1",
    "status": "payout_completed",
    "statusDetails": None,
    "received_at": "2026-12-14T10:00:02Z",
    "observed_at": "2026-12-14T10:00:02Z",
}
W2 = {
    "ref": "W2",
    "payment_id": PAYMENT,
    "receipt_id": "rc_2",
    "event_id": "ev_3",
    "status": "cancelled",
    "statusDetails": "payment_returned",
    "received_at": RETURN,
    "observed_at": RETURN,
}


def ingress(tmp_path, **changes):
    payload = {
        "source": "ingress",
        "revision": "A",
        "environment": "sandbox",
        **STREAM,
        "available": True,
        "intervals": [[START, END]],
        "records": [],
        **changes,
    }
    path = tmp_path / "ingress.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def search(path, *, payment=PAYMENT, mapped_id=PAYMENT, revision="A"):
    return find_webhook_receipts(
        payment, scope=demo_scope("run_s05", revision=revision), path=path, mapped_id=mapped_id
    )


def test_s05_04_empty_search_has_explicit_complete_coverage(tmp_path):
    result = search(ingress(tmp_path))
    assert json.loads(result.model_dump_json()) == {
        "schema_version": "1",
        "source": "ingress",
        "query_ref": "WQ1",
        "queried_id": PAYMENT,
        "as_of": END,
        "outcome": "ok",
        "reason_code": None,
        "records": [],
        "coverage": {
            "kind": "interval",
            **STREAM,
            "requested": [START, END],
            "covered": [START, END],
            "completeness": "complete",
        },
    }


def test_s05_04_explicit_outage_has_reason_and_no_records(tmp_path):
    result = search(ingress(tmp_path, available=False, intervals=[]))
    assert result.outcome == "unavailable"
    assert result.reason_code == "ingress_unavailable"
    assert result.records == ()
    assert result.coverage.kind == "unknown"
    assert result.query_ref == "WQ1"


def test_s05_04_broken_read_is_not_an_outage(tmp_path):
    with pytest.raises(FileNotFoundError):
        search(tmp_path / "missing.json")


def test_s05_04_access_denied_is_an_execution_error(tmp_path, monkeypatch):
    path = ingress(tmp_path)

    def deny(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(type(path), "open", deny)
    with pytest.raises(PermissionError):
        search(path)


@pytest.mark.parametrize(
    "change",
    [
        {"intervals": [[END, START]]},
        {"records": [STREAM | W1 | {"observed_at": "2026-12-16T09:00:00"}]},
        {"available": "false"},
        {"available": False, "intervals": [], "records": [STREAM | W1]},
        {"available": False, "intervals": [[START, END]]},
    ],
)
def test_s05_04_invalid_input_cannot_become_an_outage(tmp_path, change):
    path = ingress(tmp_path, **change)
    with pytest.raises(ValueError):
        search(path)


def test_s05_04_invalid_log_error_does_not_echo_private_row_values(tmp_path):
    path = ingress(tmp_path, records=[STREAM | W1 | {"extra": "private_value"}])
    with pytest.raises(ValueError) as exc:
        search(path)
    assert "private_value" not in str(exc.value)


def test_s05_04_reject_duplicate_json_keys(tmp_path):
    path = ingress(tmp_path)
    raw = path.read_text(encoding="utf-8")
    path.write_text('{"available": false,' + raw[1:], encoding="utf-8")
    with pytest.raises(ValueError):
        search(path)


@pytest.mark.parametrize(
    ("payment", "mapped_id"),
    [(PAYMENT, None), ("pid_other", PAYMENT), (" ", " "), (123, 123)],
)
def test_s05_01_unauthorized_queries_fail_before_open(tmp_path, payment, mapped_id):
    with pytest.raises(ValueError):
        search(tmp_path / "missing.json", payment=payment, mapped_id=mapped_id)


def test_s05_01_only_ingress_needed_after_mapping(tmp_path):
    path = ingress(tmp_path, revision="B", records=[STREAM | W1])
    result = search(path, revision="B")
    assert result.query_ref == "WQ1"
    assert result.outcome == "ok"
    assert result.coverage.completeness == "complete"
    assert json.loads(result.model_dump_json())["records"] == [W1]
    assert type(result.records[0]) is WebhookReceipt


@pytest.mark.parametrize(
    "change",
    [
        {"revision": "F"},
        {"environment": "other"},
        {"account": "other"},
        {"destination": "wh_2"},
        {"family": "other"},
        {"source": "provider"},
    ],
)
@pytest.mark.parametrize("available", [True, False])
def test_s05_01_reject_wrong_log_even_for_outage(tmp_path, change, available):
    path = ingress(tmp_path, available=available, intervals=[], **change)
    with pytest.raises(ValueError):
        search(path)


def test_s05_02_w1_does_not_imply_complete_coverage(tmp_path):
    result = search(ingress(tmp_path, intervals=[[START, STOP]], records=[STREAM | W1]))
    assert [row.ref for row in result.records] == ["W1"]
    assert result.coverage.completeness == "partial"
    assert result.coverage.requested == (datetime.fromisoformat(START), datetime.fromisoformat(END))
    assert result.coverage.covered == (datetime.fromisoformat(START), datetime.fromisoformat(STOP))


@pytest.mark.parametrize(
    "intervals",
    [
        [],
        [[AFTER, AFTER]],
        [[START, STOP], [RETURN, END]],
        [[RETURN, END], [START, STOP]],
        [[START, STOP], ["2026-12-16T08:59:00.000001Z", END]],
    ],
)
def test_s05_02_no_invented_bounds_or_bridged_holes(tmp_path, intervals):
    result = search(ingress(tmp_path, intervals=intervals))
    assert result.outcome == "ok"
    assert result.coverage.kind == "unknown"


@pytest.mark.parametrize(
    ("intervals", "covered", "completeness"),
    [
        ([[BEFORE, AFTER]], [START, END], "complete"),
        ([[RETURN, END], [START, RETURN]], [START, END], "complete"),
        ([[RETURN, END], [EARLY, RETURN], [START, STOP]], [START, END], "complete"),
        ([[START, STOP], [EARLY, EARLY], [STOP, END]], [START, END], "complete"),
        ([[STOP, AFTER]], [STOP, END], "partial"),
        ([[BEFORE, START]], [START, START], "partial"),
    ],
)
def test_s05_02_clip_and_merge_connected_intervals(tmp_path, intervals, covered, completeness):
    result = search(ingress(tmp_path, intervals=intervals))
    assert result.coverage.completeness == completeness
    assert result.coverage.covered == tuple(map(datetime.fromisoformat, covered))


def test_s05_02_earlier_cutoff_truncates_both_bounds_and_hides_w2(tmp_path):
    path = ingress(tmp_path, revision="C", records=[STREAM | W1, STREAM | W2])
    result = search(path, revision="C")
    expected = (datetime.fromisoformat(START), datetime.fromisoformat(EARLY))
    assert result.coverage.requested == result.coverage.covered == expected
    assert result.coverage.completeness == "complete"
    assert [row.ref for row in result.records] == ["W1"]


@pytest.mark.parametrize(
    ("intervals", "kind"),
    [([[START, RETURN]], "interval"), ([[START, STOP], [RETURN, END]], "unknown")],
)
def test_s05_03_preserve_positive_receipts_in_partial_logs(tmp_path, intervals, kind):
    path = ingress(tmp_path, records=[STREAM | W1, STREAM | W2], intervals=intervals)
    result = search(path)
    assert result.coverage.kind == kind
    if kind == "interval":
        assert result.coverage.completeness == "partial"
    assert json.loads(result.model_dump_json())["records"] == [W1, W2]


@pytest.mark.parametrize(
    "change",
    [
        {"account": "other"},
        {"destination": "wh_2"},
        {"family": "other"},
        {"payment_id": "pid_other"},
        {"received_at": BEFORE},
        {"received_at": AFTER},
        {"observed_at": AFTER},
    ],
)
def test_s05_05_filter_each_scope_and_time_dimension_independently(tmp_path, change):
    path = ingress(tmp_path, records=[STREAM | W1, STREAM | W2 | change])
    result = search(path)
    assert [row.ref for row in result.records] == ["W1"]
    assert result.coverage.completeness == "complete"


def test_s05_05_preserve_repeat_deliveries_and_both_inclusive_bounds(tmp_path):
    first = W2 | {"received_at": START, "observed_at": END}
    repeat = W2 | {
        "ref": "W3",
        "receipt_id": "rc_3",
        "received_at": END,
        "observed_at": END,
    }
    result = search(ingress(tmp_path, records=[STREAM | first, STREAM | repeat]))
    assert json.loads(result.model_dump_json())["records"] == [first, repeat]


def test_s05_05_rotated_mapping_keeps_raw_status_without_event_id(tmp_path):
    rotated = "pid_other"
    row = W2 | {"payment_id": rotated, "event_id": None, "statusDetails": "other"}
    path = ingress(tmp_path, records=[STREAM | W1, STREAM | row])
    result = search(path, payment=rotated, mapped_id=rotated)
    assert result.queried_id == rotated
    assert json.loads(result.model_dump_json())["records"] == [row]
