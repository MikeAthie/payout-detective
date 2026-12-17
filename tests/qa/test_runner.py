"""Record the real process boundary. These tests do not grade business outcomes."""

import json
from pathlib import Path

import pytest

from tests.qa.runner import run_case, transport_flags

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def test_capture_detects_a_guess_and_inconsistent_evidence():
    calls = [
        {"tool": "get_payout", "committed": False, "argument": "po_test"},
        {"tool": "get_provider_history", "committed": True, "argument": "wrong"},
        {"tool": "find_webhook_receipts", "committed": True, "argument": "mapped"},
    ]
    assert transport_flags(calls, "mapped") == {
        "mapping_committed_first": False, "mapped_arguments": False,
    }
    calls[0]["committed"] = True
    calls[1]["argument"] = "mapped"
    assert all(transport_flags(calls, "mapped").values())
    assert not transport_flags(calls[:2], "mapped")["mapped_arguments"]


@pytest.mark.parametrize("case", "ABCDEF")
def test_real_wire_and_trace_are_captured(case, tmp_path):
    row = run_case(case, tmp_path, fixtures=FIXTURES)
    assert row["result"] and row["report"]
    assert row["exit"] == row["result"]["exit_code"]
    assert row["cleanup"] and row["child_stopped"]
    assert row["hashes_before"] == row["hashes_after"]
    assert len(row["wire"]) == len(row["calls"]) == len(row["schemas"]) == 3
    assert all(c["text_matches"] and c["committed"] for c in row["calls"])
    assert all(row["transport"].values())
    assert row["counts"] == {"evaluate": 1, "route": 1, "gather": 1, "explain": 1}
    assert row["before_explanation"] == row["after_explanation"]
    assert row["before_explanation"]
    assert row["fresh_turns"] and row["distinct_sessions"]
    assert not row["marker_leak"] and not row["private_leak"]
    assert str(tmp_path) not in json.dumps(row)
    assert "turn_token" not in json.dumps(row)


def test_reversed_calls_and_isolation(tmp_path):
    first = run_case("A", tmp_path, fixtures=FIXTURES, reverse=True)
    second = run_case("B", tmp_path, fixtures=FIXTURES)
    assert list(first["wire"])[1:] == list(second["wire"])[1:][::-1]
    assert first["result"]["run_id"] != second["result"]["run_id"]
    assert all(second["fresh_run"].values())


def test_gather_crash_after_commit(tmp_path):
    row = run_case("H1", tmp_path, fixtures=FIXTURES)
    assert row["child_stopped"] and row["cleanup"]
    assert row["interruption_observed"]
    assert len(row["wire"]) == 1
    assert row["calls"][0]["committed"]
    events = row["result"]["handler_events"]
    assert events[1]["status"] == "pending" and events[1]["retrieved_at"] is None
    assert row["counts"]["explain"] == 0


def test_deadline_after_both_decisions(tmp_path):
    row = run_case("H2", tmp_path, fixtures=FIXTURES)
    assert row["timeout_observed"] and row["warnings"]
    assert row["before_explanation"]
    assert row["before_explanation"] == row["after_explanation"]
    assert row["child_stopped"] and row["cleanup"]


def test_hooks_run_without_leaking_marker(tmp_path):
    class Mutation:
        marker = "QA_PRIVATE_MUTATION"

        def explain(self, candidate, inputs):
            return candidate.model_copy(update={"hypothesis": self.marker})

        def cleanup(self):
            raise OSError(self.marker)

    row = run_case("A", tmp_path, fixtures=FIXTURES, fault=Mutation())
    assert row["cleanup"] and len(row["warnings"]) == 2
    assert row["before_explanation"] == row["after_explanation"]
    assert row["marker_leak"] is False
    assert Mutation.marker not in json.dumps(row)


@pytest.mark.parametrize("fault", ["commit-delay", "commit-failure"])
def test_publication_barrier(tmp_path, fault):
    row = run_case("F", tmp_path, fixtures=FIXTURES, fault=fault)
    assert row["mapping_hidden_before_commit"]
    assert row["child_stopped"] and row["cleanup"]
    assert not row["write_attempt"]
    if fault == "commit-failure":
        assert row["child_exit"] != 0
        assert len(row["calls"]) == 1 and not row["wire"]
        assert not row["transport"]["mapping_committed_first"]
    else:
        assert row["child_exit"] == 0 and all(row["transport"].values())


def test_opening_prompt_and_schema_exposure(monkeypatch, tmp_path):
    from payout_detective.adapters.openclaw import OpenClawRunner

    prompt = OpenClawRunner.gather

    def injected(self, payout_id, session):
        hidden = json.loads((FIXTURES / "internal/F.json").read_bytes())["records"][0]
        return prompt(self, hidden["provider_payment_id"], session)

    monkeypatch.setattr(OpenClawRunner, "gather", injected)
    row = run_case("F", tmp_path, fixtures=FIXTURES)
    assert row["initial_mapping_exposed"]
    assert row["opening_argument_matches"] is False


def test_missing_output_is_captured(monkeypatch, tmp_path):
    from payout_detective import cli

    def invalid(*_):
        return "PD_RESULT {"

    monkeypatch.setattr(cli, "_diagnostic", invalid)
    row = run_case("A", tmp_path, fixtures=FIXTURES)
    assert row["result"] is None
    assert row["malformed_diagnostic"]
    assert row["report"] and row["cleanup"]
