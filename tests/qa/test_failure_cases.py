"""Verify fault injection separately from any campaign's independent grading."""
from pathlib import Path
import json

import pytest

from payout_detective.adapters import openclaw
from tests.qa.campaign import OWNERS, save
from tests.qa.failure_cases import CASES, capture

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def test_coverage():
    assert set().union(*CASES.values()) == set(OWNERS["P08"].split())
    assert all(slug.startswith("fault-") for slug in CASES)


@pytest.mark.parametrize("name", CASES)
def test_distinct_faults(name, tmp_path):
    observation = capture(name, tmp_path / "trials", FIXTURES)
    save(tmp_path / "capture.json", observation)
    assert observation["cleanup"] and not observation["private_leak"]
    assert observation["hashes_before"] == observation["hashes_after"]
    assert not observation["marker_leak"]
    serialized = json.dumps(observation)
    assert "QA_UNSAFE_MARKER" not in serialized
    assert "turn_token" not in serialized
    details = observation["fault"]
    assert details["injected"] and "blocked_reason" not in observation
    result = observation["result"]
    if name == "fault-before-manifest":
        assert result is None and observation["exit"] == 5
        assert observation["warnings"] and not any(observation["counts"].values())
        return

    assert observation["exit"] == result["exit_code"]
    if name == "fault-unknown-policy":
        assert result["diagnostics"] == ["setup_failed"]
        assert result["route"] is None and result["assessment"] is None
        assert observation["exit"] == 5 and not any(observation["counts"].values())
        return

    assert observation["child_stopped"]
    if name == "fault-gather-shutdown":
        assert not details["seal_called"]
        assert observation["exit"] == 5 and result["assessment"] is None
        assert "shutdown_unconfirmed" in result["diagnostics"]
        assert not observation["counts"]["explain"]
        return

    assert details["seal_called"] and details["mcp_stopped_before_seal"]
    if name == "fault-isolation":
        assert observation["prior_run"]["cleanup"]
        assert all(observation["fresh_run"].values())
        assert set(details["distinct"]) == {"scope", "run", "gather", "explain", "trace", "token"}
        assert all(details["distinct"].values())
        assert not any(details["prior_event_seen"].values())
        assert details["prior_event_seen"].keys() == {"wire", "trace", "prompt", "terminal"}
        return

    assert observation["before_explanation"] == observation["after_explanation"]
    assert observation["before_explanation"].keys() == {"assessment", "route"}
    assert observation["warnings"]
    assert details["process_stopped"] and details["shutdown_checked"]
    assert details["phase"] == "explanation"
    assert details["stub_exit"] == 0
    if name == "fault-malformed-plan":
        assert result["diagnostics"] == ["invalid_plan"]
        assert result["explanation_status"] == "rejected" and observation["exit"] == 4
    elif name == "fault-broken-envelope":
        assert result["diagnostics"] == ["invalid_envelope"]
        assert result["explanation_status"] == "failed" and observation["exit"] == 4
    elif name == "fault-explain-shutdown":
        assert result["diagnostics"] == ["shutdown_failed", "shutdown_unconfirmed"]
        assert result["explanation_status"] == "failed" and observation["exit"] == 5
    elif name == "fault-rejected-cleanup":
        assert result["diagnostics"] == ["invalid_plan", "cleanup_failed"]
        assert result["explanation_status"] == "rejected" and observation["exit"] == 5
        assert details["cleanup_injected"] and len(observation["warnings"]) == 2
    else:
        pytest.fail(name)


def test_injected_prior_reference_detected(monkeypatch, tmp_path):
    prompt = openclaw._explanation_prompt

    def contaminated(inputs):
        text = prompt(inputs)
        return "P3 " + text

    monkeypatch.setattr(openclaw, "_explanation_prompt", contaminated)
    row = capture("fault-isolation", tmp_path, FIXTURES)
    assert row["fault"]["prior_event_seen"]["prompt"]
    assert not row["fault"]["prior_event_seen"]["wire"]


def test_a_failed_stub_cannot_claim_injection(monkeypatch, tmp_path):
    # A marker in stderr alone cannot establish a malformed plan in an envelope.
    launch = openclaw._execute

    def wrong_command(argv, prompt, session, env):
        return launch([*argv[:3], "import sys;sys.exit(19)"], prompt, session, env)

    monkeypatch.setattr(openclaw, "_execute", wrong_command)
    row = capture("fault-malformed-plan", tmp_path, FIXTURES)
    assert row["blocked_reason"] == "fault_not_reached"
    assert not row["fault"]["injected"]
    assert row["fault"]["stub_exit"] == 19
