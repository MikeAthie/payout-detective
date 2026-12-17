import json
from pathlib import Path

import pytest
from tests.qa import campaign as c


def test_attempts_and_freeze(tmp_path):
    root = tmp_path / 'records'
    c.prepare(root, {"candidate": "fake"}, ["original"])
    first = c.begin(root, 'original', "A", "offline", ["S01-01"])
    with pytest.raises(ValueError):
        c.seal(root)
    c.end(root, first, {"exit": None, "reason": "launch_failed"}, "BLOCKED")
    retry = c.begin(root, 'original', "A", "offline", ["S01-01"], retry=first)
    c.end(root, retry, {"exit": 3, "pending": True})
    with pytest.raises((ValueError, FileExistsError)):
        c.end(root, first, {})
    digest = c.seal(root)
    assert len(c.verify(root, digest)["attempts"]) == 2
    with pytest.raises(ValueError):
        c.begin(root, "original", "A", "offline", ["S01-01"])
    (root / "attempts" / (first + ".json")).write_text("{}")
    with pytest.raises(ValueError):
        c.verify(root, digest)


def test_schedule_and_coverage(tmp_path):
    assert len(c.schedule()) == len(set(c.schedule())) == 20
    assert list(c.schedule().values()) == list("ABCDEF") * 3 + ["denied", "restored"]
    assert len(c.coverage()) == 52
    c.prepare(tmp_path / 'x', {}, ["test", "missing"])
    uid = c.begin(tmp_path / 'x', 'test', 'B', 'offline', ['S01-01'])
    with pytest.raises(ValueError):
        c.end(tmp_path / 'x', uid, {'turn_token': 'unsafe'})
    with pytest.raises(ValueError):
        c.end(tmp_path / 'x', uid, {'report': 'unsafe MUTATION_SENTINEL'})
    c.end(tmp_path / 'x', uid, {'exit': 0})
    with pytest.raises(ValueError):
        c.seal(tmp_path / 'x')


def test_rotation(tmp_path):
    root = Path(__file__).resolve().parents[2] / "fixtures"
    c.stage(root, tmp_path / "trial")
    value = lambda f: json.loads(f.read_bytes())["records"][0]["provider_payment_id"]
    new = value(tmp_path / "trial/internal/F.json")
    assert new not in (value(root / 'internal/F.json'), value(root / 'internal/A.json'))
    assert len(c.hashes(tmp_path / 'trial')) == 18
    for src in ("provider", "ingress"):
        assert new in (tmp_path / f"trial/{src}/F.json").read_text()


def test_diagnostic_qa_only(monkeypatch):
    from payout_detective import cli
    from types import SimpleNamespace
    from payout_detective.domain.model import IngressCoverage
    cov = IngressCoverage.model_validate_json(json.dumps(dict(
        kind="interval", completeness="partial", account="acct_demo", destination="wh_1",
        family="payment_status_update", requested=["2026-12-14T10:00:00Z","2026-12-16T10:00:00Z"],
        covered=["2026-12-14T10:00:00Z","2026-12-16T08:59:00Z"])))
    assessment = SimpleNamespace(ingress_coverage=cov, timeline=[])
    monkeypatch.delenv('PAYOUT_DETECTIVE_QA', raising=False)
    assert cli._qa_detail(assessment) == {}
    monkeypatch.setenv("PAYOUT_DETECTIVE_QA", "1")
    assert cli._qa_detail(assessment)["ingress_coverage"]["covered"][-1].endswith("08:59:00Z")
    assert cli._qa_detail(None) == {}


@pytest.fixture
def committed_lookup(monkeypatch):
    from datetime import UTC, datetime
    from payout_detective.domain.model import CallRecord, LookupResult, PayoutView, PointCoverage

    monkeypatch.setenv("PAYOUT_DETECTIVE_QA", "1")
    now = datetime.now(UTC)
    record = PayoutView(
        attempt_id="a_42", provider_payment_id="pid_test", payment_id="po_unit", ref="L1",
        status="completed", updated_at=now, observed_at=now,
    )
    result = LookupResult(
        source="internal", schema_version="1", query_ref="LQ1", queried_id="po_unit",
        as_of=now, outcome="ok", reason_code=None, records=(record,),
        coverage=PointCoverage(kind="point", as_of=now),
    )
    return CallRecord(
        run_id="unit", scope_id="unit", fixture_revision="A", call_id="unit_1", sequence=1,
        tool="get_payout", arguments_json='{"payout_id":"po_unit"}',
        started_at=now, retrieved_at=now, status="ok", result=result,
    )


def test_attempt_projection_is_qa_only(monkeypatch, committed_lookup):
    from payout_detective.cli import _qa_event

    assert _qa_event(committed_lookup)["attempt_id"] == "a_42"
    monkeypatch.delenv("PAYOUT_DETECTIVE_QA")
    assert _qa_event(committed_lookup) == {}
    monkeypatch.setenv("PAYOUT_DETECTIVE_QA", "0")
    assert _qa_event(committed_lookup) == {}


@pytest.mark.parametrize("unsafe", ["a_", "a_bad", "a_1\n", "a_1QA_UNSAFE_MARKER", "a_４", "a_1/2"])
def test_attempt_projection_rejects_unsafe_ids(committed_lookup, unsafe):
    from payout_detective.cli import _qa_event

    result = committed_lookup.result
    record = result.records[0].model_copy(update={"attempt_id": unsafe})
    invalid = result.model_copy(update={"records": (record,)})
    event = _qa_event(committed_lookup.model_copy(update={"result": invalid}))
    assert "attempt_id" not in event


def test_attempt_projection_requires_exactly_one_successful_internal_commit(committed_lookup):
    from payout_detective.cli import _qa_event

    result = committed_lookup.result
    for change in (
        {"tool": "find_webhook_receipts"}, {"status": "pending"}, {"status": "error"},
        {"error_code": "invalid_result"}, {"retrieved_at": None}, {"result": None},
        {"result": result.model_copy(update={"source": "provider"})},
        {"result": result.model_copy(update={"outcome": "ambiguous", "records": ()})},
        {"result": result.model_copy(update={"outcome": "unavailable"})},
        {"result": result.model_copy(update={"records": result.records * 2})},
    ):
        assert "attempt_id" not in _qa_event(committed_lookup.model_copy(update=change))


def test_attempt_projection_matches_committed_mcp_wire(tmp_path):
    from tests.qa.runner import run_case

    fixtures = Path(__file__).resolve().parents[2] / "fixtures"
    row = run_case("F", tmp_path, fixtures=fixtures)
    first, *others = row["result"]["handler_events"]
    assert row["calls"][0]["committed"] and row["calls"][0]["text_matches"]
    assert first["attempt_id"] == row["wire"]["get_payout"]["records"][0]["attempt_id"]
    assert len(others) == 2 and all("attempt_id" not in event for event in others)
    assert row["child_stopped"] and row["cleanup"]
