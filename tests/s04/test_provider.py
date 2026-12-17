"""Independent synthetic source examples for the S04 reader contract."""

import errno
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.provider import get_provider_history

PAYMENT = "pid_7K2M"
START = "2026-12-14T10:00:00Z"
END = "2026-12-16T10:00:00Z"
RETURN = "2026-12-16T09:00:00Z"


def event(**changes):
    return {
        "ref": "P3",
        "payment_id": PAYMENT,
        "event_id": "ev_3",
        "status": "cancelled",
        "statusDetails": "payment_returned",
        "occurred_at": RETURN,
        "observed_at": RETURN,
        **changes,
    }


def write_fixture(tmp_path, **changes):
    path = tmp_path / "provider" / "A.json"
    path.parent.mkdir(exist_ok=True)
    fixture = {
        "source": "provider",
        "revision": "A",
        "environment": "sandbox",
        "account": "acct_demo",
        "attempt_id": "a_1",
        "payment_id": PAYMENT,
        "available": True,
        "intervals": [[START, END]],
        "records": [event()],
        **changes,
    }
    path.write_text(json.dumps(fixture), encoding="utf-8")
    return path


def read(path, *, scope=None, supplied=PAYMENT, mapped=PAYMENT):
    return get_provider_history(
        supplied, scope=scope or demo_scope("s04"), path=path, mapped_id=mapped
    )


@pytest.mark.parametrize(("minute", "expected"), [(5, ()), (12, ("P3",))])
def test_s04_02_late_observation(tmp_path, minute, expected):
    path = write_fixture(tmp_path, records=[event(observed_at="2026-12-16T09:12:00Z")])
    cutoff = datetime(2026, 12, 16, 9, minute, tzinfo=UTC)
    scope = demo_scope("late").model_copy(update={"as_of": cutoff})

    result = read(path, scope=scope)

    assert tuple(row.ref for row in result.records) == expected
    assert result.as_of == cutoff
    assert result.coverage.requested == (scope.start, cutoff)
    assert result.coverage.covered == (scope.start, cutoff)
    assert result.coverage.completeness == "complete"
    if result.records:
        assert result.records[0].occurred_at == datetime.fromisoformat(RETURN)
        assert result.records[0].observed_at == cutoff


@pytest.mark.parametrize(
    ("status", "detail"),
    [
        ("cancelled", "payment_returned"),
        ("cancelled", "merchant_requested"),
        ("cancelled", None),
        ("New_RAW_status", "ProviderDetail"),
    ],
)
def test_s04_01_raw_fields(tmp_path, status, detail):
    path = write_fixture(tmp_path, records=[event(status=status, statusDetails=detail)])
    result = read(path)

    assert (result.schema_version, result.source, result.query_ref) == (
        "1",
        "provider",
        "PQ1",
    )
    assert result.queried_id == PAYMENT
    assert (result.outcome, result.reason_code) == ("ok", None)
    (row,) = result.records
    assert (row.status, row.statusDetails) == (status, detail)


@pytest.mark.parametrize(
    ("occurred", "observed", "visible"),
    [
        (None, RETURN, True),
        (None, "2026-12-16T10:00:01Z", False),
        (END, END, True),
        ("2026-12-16T10:00:01Z", END, False),
        (START, START, True),
        ("2026-12-14T09:59:59Z", START, False),
        (None, "2026-12-14T09:59:59Z", False),
    ],
)
def test_s04_02_inclusive_window(tmp_path, occurred, observed, visible):
    path = write_fixture(
        tmp_path, records=[event(occurred_at=occurred, observed_at=observed)]
    )
    result = read(path)

    if visible:
        (row,) = result.records
        assert row.occurred_at == (
            datetime.fromisoformat(occurred) if occurred else None
        )
        assert row.observed_at == datetime.fromisoformat(observed)
    else:
        assert result.records == ()


@pytest.mark.parametrize(
    ("supplied", "mapped"),
    [(PAYMENT, None), ("pid_other", PAYMENT), (" ", " "), (None, None), (42, 42)],
)
def test_s04_04_authorize_before_open(tmp_path, supplied, mapped):
    # A speculative read of this absent file would instead raise FileNotFoundError.
    with pytest.raises(ValueError):
        read(tmp_path / "missing.json", supplied=supplied, mapped=mapped)


@pytest.mark.parametrize("sequences", [(8, 3), (0, None), (None, None)])
def test_s04_05_ties_are_not_resolved_by_the_reader(tmp_path, sequences):
    first = event()
    second = event(ref="P2", event_id="ev_2", status="failed", statusDetails=None)
    for row, sequence in zip((first, second), sequences, strict=True):
        if sequence is not None:
            row["sequence"] = sequence
    path = write_fixture(tmp_path, records=[first, second])

    result = read(path)

    assert [(row.ref, row.event_id, row.sequence) for row in result.records] == [
        ("P3", "ev_3", sequences[0]),
        ("P2", "ev_2", sequences[1]),
    ]


def test_s04_03_explicit_outage_after_success_on_same_path(tmp_path):
    path = write_fixture(tmp_path)
    assert [row.ref for row in read(path).records] == ["P3"]

    write_fixture(tmp_path, available=False, records=[], intervals=[])
    result = read(path, scope=demo_scope("second-run"))

    assert (result.query_ref, result.outcome) == ("U1", "unavailable")
    assert result.reason_code == "provider_unavailable"
    assert result.coverage.kind == "unknown"
    assert result.records == ()
    assert "payment_returned" not in result.model_dump_json()


def test_s04_03_denial_after_success_is_an_execution_error(tmp_path, monkeypatch):
    path = write_fixture(tmp_path)
    assert read(path).records
    denied = PermissionError(errno.EACCES, "denied", str(path))

    def deny_open(self, *args, **kwargs):
        assert self == path
        raise denied

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", deny_open)
        with pytest.raises(PermissionError) as error:
            read(path)
    assert error.value is denied
    assert error.value.errno == errno.EACCES


def test_s04_03_missing_file_is_an_execution_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        read(tmp_path / "missing.json")


@pytest.mark.parametrize(
    "changes",
    [
        {"available": False, "intervals": []},
        {"available": False, "records": []},
        {"available": "false", "records": [], "intervals": []},
        {"source": "internal"},
        {"revision": "B"},
        {"account": "another_account"},
        {"environment": "another_environment"},
        {"intervals": [[END, START]]},
        {"records": [event(status=123)]},
        {"records": [event(statusDetails=False)]},
        {"records": [event(occurred_at="2026-12-16T09:00:00")]},
        {"records": [event(observed_at="2026-12-16T09:00:00")]},
        {"records": [event(sequence="7")]},
        {"records": [event(extra_field="unexpected")]},
    ],
)
def test_s04_03_invalid_source_is_not_an_outage(tmp_path, changes):
    path = write_fixture(tmp_path, **changes)
    with pytest.raises(ValueError):
        read(path)


def test_s04_03_duplicate_keys_are_rejected(tmp_path):
    path = write_fixture(tmp_path)
    raw = path.read_text(encoding="utf-8")
    path.write_text(
        raw.replace('"status":', '"status": "failed", "status":'), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        read(path)


@pytest.mark.parametrize("changes", [{"payment_id": "pid_else"}, {"attempt_id": "a_2"}])
def test_s04_04_absent_scoped_object(tmp_path, changes):
    path = write_fixture(tmp_path, records=[], **changes)
    result = read(path)

    assert (result.outcome, result.query_ref) == ("not_found", "PQ1")
    assert result.reason_code == "provider_not_found"
    assert result.coverage.kind == "unknown"
    assert result.records == ()


def test_s04_04_filter_foreign_rows_under_rotated_mapping(tmp_path):
    rotated = "pid_fresh"
    path = write_fixture(
        tmp_path,
        payment_id=rotated,
        records=[
            event(ref="foreign"),
            event(payment_id=rotated),
        ],
    )
    result = read(path, supplied=rotated, mapped=rotated)

    assert result.queried_id == rotated
    assert [row.ref for row in result.records] == ["P3"]
    assert PAYMENT not in result.model_dump_json()


def test_s04_03_empty_history_is_not_an_outage(tmp_path):
    result = read(write_fixture(tmp_path, records=[]))
    assert (result.outcome, result.query_ref) == ("ok", "PQ1")
    assert result.reason_code is None
    assert result.coverage.completeness == "complete"
    assert result.records == ()


@pytest.mark.parametrize(
    ("intervals", "covered", "completeness"),
    [
        ([[START, RETURN]], (START, RETURN), "partial"),
        ([[RETURN, END]], (RETURN, END), "partial"),
        ([[RETURN, END], [START, RETURN]], (START, END), "complete"),
        ([[RETURN, END], [START, END]], (START, END), "complete"),
        (
            [["2026-12-16T09:30:00Z", END], [START, RETURN]],
            (START, RETURN),
            "partial",
        ),
        (
            [["2026-12-13T00:00:00Z", RETURN], [START, "2026-12-15T01:00:00Z"]],
            (START, RETURN),
            "partial",
        ),
        (
            [[RETURN, "2026-12-16T12:00:00Z"], ["2026-12-13T00:00:00Z", START]],
            (START, START),
            "partial",
        ),
    ],
)
def test_s04_coverage_reports_only_a_continuous_interval(
    tmp_path, intervals, covered, completeness
):
    path = write_fixture(tmp_path, intervals=intervals)
    result = read(path)

    assert result.outcome == "ok"
    assert [row.ref for row in result.records] == ["P3"]
    assert result.coverage.kind == "interval"
    assert result.coverage.requested == (
        datetime.fromisoformat(START),
        datetime.fromisoformat(END),
    )
    assert result.coverage.covered == tuple(map(datetime.fromisoformat, covered))
    assert result.coverage.completeness == completeness


@pytest.mark.parametrize(
    "intervals", [[], [["2026-12-17T01:00:00Z", "2026-12-17T02:00:00Z"]]]
)
def test_s04_no_usable_coverage_does_not_establish_completeness(tmp_path, intervals):
    result = read(write_fixture(tmp_path, intervals=intervals))
    assert (result.outcome, result.coverage.kind) == ("ok", "unknown")
    assert [row.ref for row in result.records] == ["P3"]


@pytest.mark.parametrize(
    ("revision", "query", "outcome", "refs"),
    [
        ("A", "PQ1", "ok", ("P1", "P2", "P3")),
        ("B", "U1", "unavailable", ()),
        ("C", "PQ1", "ok", ("P1", "P2")),
    ],
)
def test_s04_shared_provider_examples(revision, query, outcome, refs):
    scope = demo_scope(f"fixture-{revision}", revision)
    path = (
        Path(__file__).resolve().parents[2]
        / "fixtures"
        / "provider"
        / f"{revision}.json"
    )
    result = read(path, scope=scope)
    assert (result.query_ref, result.outcome) == (query, outcome)
    assert tuple(row.ref for row in result.records) == refs
    if outcome == "ok":
        assert result.coverage.covered == (scope.start, scope.as_of)
    if revision == "C":
        assert "payment_returned" not in result.model_dump_json()
        assert "P3" not in result.model_dump_json()
