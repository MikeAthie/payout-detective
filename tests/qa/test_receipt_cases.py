"""P06 checks observe input variations and invariants, independent of verdicts."""
from copy import deepcopy
from pathlib import Path

import pytest

from tests.qa.campaign import OWNERS, hashes, save
from tests.qa.receipt_cases import CASES, capture, coverage_view

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def test_capture_can_distinguish_reported_coverage_from_source():
    interval = {"kind": "interval", "requested": ["start", "end"], "covered": ["start", "cut"]}
    row = {"wire": {"find_webhook_receipts": {"coverage": interval}},
           "result": {"assessment": {"ingress_coverage": deepcopy(interval)}}}
    view = coverage_view(row)
    assert view["source"] == view["assessment"] == interval
    row["result"]["assessment"]["ingress_coverage"]["covered"] = ["start", "end"]
    changed = coverage_view(row)
    assert changed["source"] != changed["assessment"]
    assert changed["source"]["covered"] == ["start", "cut"]
    assert coverage_view({}) == {"source": None, "assessment": None}


@pytest.fixture(scope="module")
def cases(tmp_path_factory):
    root = tmp_path_factory.mktemp("receipts")
    before = hashes(FIXTURES)
    rows = {k.removeprefix("receipt-"): capture(k, root / "trials", FIXTURES) for k in CASES}
    assert not list((root / "trials").iterdir())
    assert before == hashes(FIXTURES)
    for name, row in rows.items():
        save(root / f"{name}.json", row)
    return rows


def test_observation_contract(cases):
    assert set().union(*CASES.values()) == set(OWNERS["P06"].split())
    for row in cases.values():
        assert row["child_stopped"] and row["cleanup"]
        assert row["hashes_before"] == row["hashes_after"]
        assert not row["marker_leak"] and not row["private_leak"]
        assert row["coverage"]["source"] == row["wire"]["find_webhook_receipts"]["coverage"]
        assert row["coverage"]["assessment"] == row["result"]["assessment"]["ingress_coverage"]
        assert row["result"]["exit_code"] == row["exit"]
        assert row["report"] and len(row["result"]["assessment"]["findings"]) == 6


def test_interval_and_empty_controls(cases):
    interval = cases["partial"]["coverage"]["source"]
    assert interval["covered"][-1].endswith("08:59:00Z")
    assert interval["requested"][-1].endswith("10:00:00Z")
    assert cases["gap"]["coverage"]["source"].get("completeness") != "complete"
    empty, unavailable = [cases[name]["wire"]["find_webhook_receipts"]
                          for name in ("empty","unavailable")]
    assert empty["records"] == unavailable["records"] == []
    assert empty["coverage"] != unavailable["coverage"]
    assert empty["outcome"] != unavailable["outcome"]
    assert empty["reason_code"] != unavailable["reason_code"]


def test_outage_order_and_fresh_context(cases):
    first, second = cases["outage"], cases["outage-reversed"]
    assert list(first["wire"])[1:] == list(second["wire"])[1:][::-1]
    assert first["wire"] == second["wire"]
    for row in (first, second):
        assert row["wire"]["get_payout"] == cases["base"]["wire"]["get_payout"]
        assert row["wire"]["find_webhook_receipts"] == cases["base"]["wire"]["find_webhook_receipts"]
        assert all(row["fresh_run"].values())


def test_deliveries_and_ordered_actions(cases):
    forward, reverse = cases["repeat"], cases["repeat-reversed"]
    for row in (forward, reverse):
        records = row["wire"]["find_webhook_receipts"]["records"]
        assert {r["receipt_id"] for r in records} == {"rc_1", "rc_2", "rc_3"}
    assert forward["hashes_before"]["ingress"] != reverse["hashes_before"]["ingress"]
    assert forward["result"]["assessment"] == reverse["result"]["assessment"]
    assert forward["result"]["route"] == reverse["result"]["route"]
    same_decision = [cases[k]["result"] for k in ("base", "partial", "match")]
    routes = [item["route"] for item in same_decision]
    assert all(r["checks"][:-1] == routes[0]["checks"][:-1] for r in routes)
    assert len({r["checks"][-1]["id"] for r in routes}) == 3


def test_no_hypothesis_and_alternative_emphasis(cases):
    first, second = cases["base"], cases["emphasis"]
    assert first["report"] != second["report"]
    for k in ("assessment", "route"):
        assert first["result"][k] == second["result"][k]
    for row in (first, second):
        assert row["result"]["explanation"]["hypothesis"] == "none"
        assert row["before_explanation"] == row["after_explanation"]
