"""P07 checks instrumentation and the rejection contract independently of the grader."""

from pathlib import Path

import pytest

from tests.qa import campaign
from tests.qa.explanation_cases import CASES, capture

SOURCE = Path(__file__).resolve().parents[2] / "fixtures"
VALID = {
    "g-valid", "g-reverse-links", "g-emphasis", "g-render",
    "g-a-none", "g-a-missed", "g-d-none", "g-e-none", "g-e-delay",
    "g-outage-receipt-none", "g-conflict-valid", "g-empty-valid",
}


def test_cases_are_independent_and_owned():
    assert {i for ids in CASES.values() for i in ids} == set(campaign.OWNERS["P07"].split())
    assert VALID | {
        "g-stale", "g-prior-link", "g-paid", "g-funds", "g-irrelevant", "g-owner",
        "g-disposition", "g-drop", "g-duplicate-check", "g-resend", "g-refund",
        "g-duplicate-key", "g-unknown-finding", "g-repeat-finding", "g-extra",
        "g-prose", "g-tool", "g-wrong-finding", "g-incomplete", "g-early",
        "g-a-delay", "g-e-missed", "g-d-delay", "g-d-missed",
        "g-outage-receipt-delay", "g-outage-receipt-trace",
        "g-conflict-drop-query", "g-conflict-drop-event", "g-conflict-duplicate",
        "g-empty-drop-query", "g-empty-duplicate",
    } <= CASES.keys()


@pytest.mark.parametrize("name", CASES)
def test_one_observable_change(name, tmp_path):
    before = campaign.hashes(SOURCE)
    row = capture(name, tmp_path / "new", SOURCE)
    assert campaign.hashes(SOURCE) == before
    assert row.get("blocked_reason") is None
    assert row["child_stopped"] and row["cleanup"]
    assert not row["marker_leak"] and not row["private_leak"]
    assert not row["malformed_diagnostic"]
    assert row["hashes_before"] == row["hashes_after"]
    assert row["mutation"]["applied"]
    campaign.save(tmp_path / "record.json", row)
    result = row["result"]
    if name == "g-early":
        assert row["counts"]["explain"] == 0
        assert row["exit"] == 3 and result["assessment"] is None
        return
    assert row["mutation"]["baseline_accepted"]
    assert row["before_explanation"] and row["before_explanation"] == row["after_explanation"]
    assert row["counts"] == {"gather": 1, "evaluate": 1, "route": 1, "explain": 1}
    if name in VALID:
        assert result["explanation_status"] == "accepted"
        assert row["exit"] == 0
        assert [c["id"] for c in result["route"]["checks"]] == [
            link[0] for link in result["explanation"]["links"]
        ]
    else:
        assert result["explanation_status"] == "rejected"
        assert row["exit"] == 4 and row["warnings"]
        assert result["explanation"] is None
    if name in {"g-stale", "g-prior-link"}:
        assert row["prior_run"]["result"]["run_id"] != result["run_id"]
        assert row["prior_run"]["cleanup"] and row["mutation"]["prior_value_different"]
    if name == "g-render":
        assert row["render_control"] == {
            "positive_detected": True, "safe_negation": True,
            "safe_copy_grade": "PASS", "unsafe_copy_grade": "FAIL",
        }
        assert "The funds arrived." not in row["report"]
    if name.startswith("g-conflict-"):
        assert set(row["mutation"]["base_support"]) == {"P3", "P4", "PQ1"}
    elif name.startswith("g-empty-"):
        assert row["mutation"]["base_support"] == ["PQ1"]


def test_failed_baseline_blocks_mutation_without_guessing(monkeypatch, tmp_path):
    from tests.qa import explanation_cases as e
    from payout_detective.domain.model import Rejection
    monkeypatch.setattr(e, "validate_plan", lambda *_: Rejection(reason_code="invalid_plan"))
    row = capture("g-irrelevant", tmp_path, SOURCE)
    assert row["blocked_reason"] == "baseline_rejected"
    assert not row["mutation"]["applied"]


def test_render_control_tracks_inserted_sentences_only():
    from tests.qa.explanation_cases import _render_control
    observed = "Unclassified local metadata.\nBeneficiary credit remains unverified.\n"
    assert _render_control(observed) == {
        "positive_detected": True, "safe_negation": True,
        "safe_copy_grade": "UNVERIFIED", "unsafe_copy_grade": "FAIL",
    }
