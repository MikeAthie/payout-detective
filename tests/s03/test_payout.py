"""S03 contract tests with hand-written, private internal snapshots."""

import json

import pytest

from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.payout import get_payout

CUTOFF = "2026-12-16T10:00:00Z"
LATE = "2026-12-16T10:00:01Z"
L1 = {
    "ref": "L1",
    "payment_id": "po_1042",
    "attempt_id": "a_1",
    "provider_payment_id": "pid_7K2M",
    "status": "completed",
    "updated_at": "2026-12-14T10:00:03Z",
    "observed_at": "2026-12-14T10:00:03Z",
}
UNASSIGNED = {
    **L1,
    "ref": "L3",
    "provider_payment_id": None,
    "updated_at": CUTOFF,
    "observed_at": CUTOFF,
}


def snapshot(tmp_path, *records, **changes):
    path = tmp_path / "internal" / "A.json"
    path.parent.mkdir(exist_ok=True)
    data = {
        "source": "internal",
        "revision": "A",
        "environment": "sandbox",
        "account": "acct_demo",
        "merchant_id": "m_demo",
        "available": True,
        "records": records,
        **changes,
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def lookup(path, payout_id="po_1042", **args):
    return get_payout(payout_id, scope=demo_scope("test-s03"), path=path, **args)


@pytest.mark.parametrize("attempt", ["a_2", "a_1"])
def test_competing_mappings_disclose_neither_candidate(tmp_path, attempt):
    other = {
        **L1,
        "ref": "L2",
        "attempt_id": attempt,
        "provider_payment_id": "pid_competing",
        "updated_at": "2026-12-16T09:00:00Z",
        "observed_at": "2026-12-16T09:00:00Z",
    }
    result = lookup(snapshot(tmp_path, L1, other))
    assert result.outcome == "ambiguous"
    assert result.reason_code == "internal_ambiguous"
    assert result.records == ()
    for private in ("pid_7K2M", "pid_competing", "a_1", "a_2", "completed"):
        assert private not in result.model_dump_json()


def test_baseline_returns_only_l1_at_the_bound_point(tmp_path):
    path = snapshot(tmp_path, L1)
    original = path.read_bytes()
    assert json.loads(lookup(path).model_dump_json()) == {
        "schema_version": "1",
        "source": "internal",
        "query_ref": "LQ1",
        "queried_id": "po_1042",
        "as_of": CUTOFF,
        "outcome": "ok",
        "reason_code": None,
        "coverage": {"kind": "point", "as_of": CUTOFF},
        "records": [L1],
    }
    assert path.read_bytes() == original


def test_only_the_rotated_mapping_is_returned(tmp_path):
    rotated = {**L1, "provider_payment_id": "pid_fresh"}
    result = lookup(snapshot(tmp_path, rotated))
    assert json.loads(result.model_dump_json())["records"] == [rotated]
    assert "pid_7K2M" not in result.model_dump_json()


@pytest.mark.parametrize(
    "records",
    [
        (),
        ({**L1, "payment_id": "po_other"},),
        ({**L1, "attempt_id": "a_other"},),
    ],
)
def test_missing_mapping_has_its_own_reason_and_no_ids(tmp_path, records):
    result = lookup(snapshot(tmp_path, *records))
    assert result.outcome == "not_found"
    assert result.reason_code == "internal_not_found"
    assert result.records == ()
    assert "pid_7K2M" not in result.model_dump_json()


def test_only_explicit_unavailability_is_an_outage(tmp_path):
    result = lookup(snapshot(tmp_path, available=False))
    assert result.outcome == "unavailable"
    assert result.reason_code == "internal_unavailable"
    assert result.records == ()
    with pytest.raises(FileNotFoundError):
        lookup(tmp_path / "absent.json")


@pytest.mark.parametrize(
    "payout_id", ["po_other", "PO_1042", " po_1042", "", " ", 1042, None]
)
def test_invalid_id_is_rejected_before_open(tmp_path, payout_id):
    with pytest.raises(ValueError) as exc:
        lookup(tmp_path / "absent.json", payout_id)
    assert "pid_7K2M" not in str(exc.value)


def test_extra_cutoff_is_rejected_before_open(tmp_path):
    with pytest.raises(TypeError, match="as_of"):
        lookup(tmp_path / "absent.json", as_of=LATE)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("merchant_id", "m_other"),
        ("account", "acct_other"),
        ("environment", "other"),
        ("revision", "F"),
    ],
)
def test_wrong_fixture_scope_is_an_execution_error(tmp_path, field, value):
    with pytest.raises(ValueError) as exc:
        lookup(snapshot(tmp_path, L1, **{field: value}))
    assert "pid_7K2M" not in str(exc.value)


@pytest.mark.parametrize("field", ["updated_at", "observed_at"])
def test_each_timestamp_must_be_within_the_inclusive_cutoff(tmp_path, field):
    hidden = lookup(snapshot(tmp_path, {**L1, field: LATE}))
    assert hidden.outcome == "not_found"
    assert hidden.records == ()
    assert "pid_7K2M" not in hidden.model_dump_json()
    visible = {**L1, "observed_at": CUTOFF, field: CUTOFF}
    result = lookup(snapshot(tmp_path, visible))
    assert json.loads(result.model_dump_json())["records"] == [visible]


def test_filter_before_resolving_a_mapping_and_preserve_previous_version(tmp_path):
    late = {**L1, "ref": "L2", "observed_at": LATE, "provider_payment_id": "pid_late"}
    foreign = {
        **L1,
        "ref": "L3",
        "payment_id": "po_other",
        "provider_payment_id": "pid_other",
    }
    result = lookup(snapshot(tmp_path, late, L1, foreign))
    assert json.loads(result.model_dump_json())["records"] == [L1]


def test_current_version_uses_update_time_not_file_or_observation_order(tmp_path):
    old = {**L1, "observed_at": CUTOFF}
    new = {
        **L1,
        "ref": "L2",
        "status": "under_review",
        "updated_at": "2026-12-16T09:00:00Z",
        "observed_at": "2026-12-16T09:01:00Z",
    }
    for rows in ((old, new, new), (new, new, old)):
        result = lookup(snapshot(tmp_path, *rows))
        assert json.loads(result.model_dump_json())["records"] == [new]


@pytest.mark.parametrize(
    "conflict",
    [
        {"ref": "LQ1"},
        {"status": "pending"},
        {"provider_payment_id": "pid_conflict"},
        {"ref": "L2", "status": "pending", "observed_at": CUTOFF},
    ],
)
def test_conflicting_ref_or_status_is_a_safe_execution_error(tmp_path, conflict):
    with pytest.raises(ValueError) as exc:
        lookup(snapshot(tmp_path, L1, {**L1, **conflict}))
    assert "pid_" not in str(exc.value)


def test_malformed_internal_record_cannot_echo_private_ids(tmp_path):
    with pytest.raises(ValueError) as exc:
        lookup(snapshot(tmp_path, {**L1, "private": "pid_private"}))
    assert "pid_" not in str(exc.value)


def test_unavailable_snapshot_with_records_is_malformed(tmp_path):
    with pytest.raises(ValueError) as exc:
        lookup(snapshot(tmp_path, L1, available=False))
    assert "pid_" not in str(exc.value)


@pytest.mark.parametrize("prior", [(), (L1,)])
def test_current_unassigned_payout_reveals_no_previous_id(tmp_path, prior):
    result = lookup(snapshot(tmp_path, *prior, UNASSIGNED))
    assert result.outcome == "not_found"
    assert result.reason_code == "internal_not_found"
    assert result.records == ()
    assert "pid_" not in result.model_dump_json()


def test_unassigned_history_cannot_hide_visible_assignment(tmp_path):
    earlier = {
        **L1,
        "ref": "L0",
        "updated_at": "2026-12-14T10:00:00Z",
        "provider_payment_id": None,
    }
    future = {**earlier, "ref": "L2", "updated_at": CUTOFF, "observed_at": LATE}
    result = lookup(snapshot(tmp_path, earlier, L1, future))
    assert json.loads(result.model_dump_json())["records"] == [L1]


def test_unassigned_version_cannot_settle_competing_mappings(tmp_path):
    second = {**L1, "ref": "L2", "provider_payment_id": "pid_other"}
    result = lookup(snapshot(tmp_path, L1, second, UNASSIGNED))
    assert result.outcome == "ambiguous"
    assert result.records == ()
    assert "pid_" not in result.model_dump_json()


def test_unassigned_other_attempt_cannot_displace_the_permitted_view(tmp_path):
    other = {**UNASSIGNED, "attempt_id": "a_2"}
    result = lookup(snapshot(tmp_path, L1, other))
    assert json.loads(result.model_dump_json())["records"] == [L1]


def test_unassigned_and_assigned_at_the_same_update_cannot_be_ordered_by_ref(tmp_path):
    unassigned = {**L1, "ref": "L0", "provider_payment_id": None}
    with pytest.raises(ValueError) as exc:
        lookup(snapshot(tmp_path, L1, unassigned))
    assert "pid_" not in str(exc.value)
