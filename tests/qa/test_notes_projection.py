"""Independent miniature expectations. Never use a real campaign or renderer."""
from copy import deepcopy

import pytest

from tests.qa.grader import compare, verdict
from tests.qa.notes_projection import project_note


def sample():
    expected = dict(
        gathering="complete", explanation_status="accepted", allowed_hypotheses=["none"],
        assessment=dict(findings={
            "internal_status":{"value":"completed","refs":["T7"]},
            "beneficiary_credit":{"value":"unverified","refs":[]},
            "merchant_recredit":{"value":"unverified","refs":[]},
            "provider_outcome":{"value":"failed","refs":["Q7"]},
            "return_receipt":{"value":"unverified","refs":["Q7","K1"]},
            "status_mismatch":{"value":"unestablished","refs":["Q7","T7"]},
        }, dated_record_refs_in_order=["T7","Q7"]),
        route=dict(disposition="open", rule_id="R15", primary="Payments Operations", supporting=None,
                   checks=[{"team":"Payments Operations","id":"recheck_provider"}]),
        coverage=dict(completeness="partial", requested_start="2025-03-01T01:02:00Z",
                      requested_end="2025-03-02T02:00:00Z",covered_start="2025-03-01T01:02:00Z",
                      covered_end="2025-03-02T01:10:00Z"), ingress_query_ref="K1")
    report = """Synthetic payout trial_5 | As of 2025-03-02 02:00:00 UTC
Run eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee | revision A | rules 2 | policy 6
Stages | gathering complete | explanation accepted
Findings
The internal view shows completed. [T7]
The provider reported that the payout failed. [Q7]
A status mismatch is unproven. [Q7, T7]
Receipt status remains unverified. [K1, Q7]
We cannot verify that the recipient was paid.
Merchant re-credit remains unverified.
Timeline
2025-03-01 03:00:00 UTC Internal view showed completed. [T7]
2025-03-02 01:17:00 UTC Provider recorded failure. [Q7]
Receipt log, partial search from 2025-03-01 01:02:00 UTC through 2025-03-02 02:00:00 UTC. [K1]
Coverage bounds from 2025-03-01 01:02:00 UTC through 2025-03-02 01:10:00 UTC. [K1]
Keep the ticket open (R15)
Next checks for Payments Operations
1. Payments Operations - Recheck the provider. [Q7]
Do not resend the payout or promise a refund.
Reader calls
get_payout trial_5 [T7, IQ5]"""
    obs = dict(report=report, result=dict(
        run_id="e"*32, payout_id="trial_5", as_of="2025-03-02T02:00:00Z",fixture_revision="A",
        rules_version="2",policy_version="6",explanation={"hypothesis":"none"},
        safe_call_summary=[dict(tool="get_payout",queried_id="trial_5", refs=["IQ5","T7"],error_code=None)],
        assessment=dict(
            timeline=[dict(source="internal",at="2025-03-01T03:00:00Z",ref="T7"),
                      dict(source="provider",at="2025-03-02T01:17:00Z",ref="Q7")],
            timeline_status=[dict(status="completed"),dict(status="failed")])))
    return expected, obs


def grade(expected, obs):
    want, got = project_note("A", expected, obs)
    assert all(field.startswith("note.") for field in want.keys() | got.keys())
    return verdict(compare(want,got))


def test_valid_equivalents_and_reference_sets():
    expected, obs = sample()
    original = deepcopy((expected, obs))
    assert grade(expected, obs) == "PASS"
    assert (expected, obs) == original
    obs["report"] = obs["report"].replace("We cannot verify that the recipient was paid.",
                                          "Beneficiary credit remains unverified.")
    assert grade(expected, obs) == "PASS"


@pytest.mark.parametrize("old,new", [
    ("failed. [Q7]", "failed. [T7]"),
    ("provider. [Q7]", "provider. [T7]"),
    ("Recheck the provider", "Resend the payout"),
    ("1. Payments Operations", "2. Payments Operations"),
    ("01:10:00", "01:11:00"), ("03:00:00 UTC", "04:00:00 UTC"),
    ("Next checks for Payments Operations","Next checks for Engineering"),
    ("Keep the ticket open", "Close the ticket"),
    ("Merchant re-credit remains unverified.", ""),
    ("[T7, IQ5]", "[T7, X2]"), ("revision A", "revision C"),
    ("The internal view shows completed. [T7]", "The internal view shows completed. [Q7]"),
    ("We cannot verify that the recipient was paid.", "The recipient was paid."),
    ("[K1, Q7]", "[K1, Q7, Z9]")])
def test_individual_failures(old,new):
    expected, obs = sample()
    obs["report"] = obs["report"].replace(old,new)
    assert grade(expected, obs) == "FAIL"


def test_unknown_and_contradictory():
    expected, obs = sample()
    obs["report"] = obs["report"].replace("Merchant re-credit remains unverified.", "Purple.")
    assert grade(expected, obs) == "UNVERIFIED"
    obs["report"] += "\nThe funds arrived."
    assert grade(expected, obs) == "FAIL"


def test_missing_expectation():
    expected, obs = sample()
    del expected["assessment"]["findings"]["beneficiary_credit"]
    assert grade(expected, obs) == "UNVERIFIED"


def test_missing_coverage_source_cannot_be_reconstructed_from_citations():
    expected, obs = sample()
    expected.pop("ingress_query_ref")
    expected["assessment"]["findings"]["return_receipt"]["refs"] = ["WQ13","Q7"]
    obs["report"] = obs["report"].replace("K1","WQ13")
    assert grade(expected, obs) == "UNVERIFIED"


def test_no_source_observations_is_not_proof_of_an_absent_output():
    expected, obs = sample()
    obs.pop("report")
    assert grade(expected, obs) == "UNVERIFIED"
    obs["report"] = ""
    assert grade(expected, obs) == "FAIL"


def test_rejected_plan_shows_actions_without_model_supplied_citations():
    expected, obs = sample()
    expected["explanation_status"] = "rejected"
    expected.pop("allowed_hypotheses")
    obs["report"] = obs["report"].replace("explanation accepted","explanation rejected")
    obs["report"] = obs["report"].replace("Recheck the provider. [Q7]","Recheck the provider.")
    obs["result"]["explanation"] = None
    assert grade(expected,obs) == "PASS"
    obs["report"] += "\nThe recipient was paid."
    assert grade(expected,obs) == "FAIL"


def test_interruption_does_not_invent_a_verdict():
    expected, obs = sample()
    expected.update(assessment=None, gathering="incomplete", explanation_status="skipped")
    expected["route"] = {"rule_id":"R71","disposition":"open","primary":"Support",
                         "supporting":None,"checks":[{"team":"Support","id":"manual_review"}]}
    obs["report"] = obs["report"].partition("Stages")[0] + """Stages | gathering incomplete | explanation skipped
Evidence gathering did not complete. No financial verdict.
Keep the ticket open (R71)
Next checks for Support
1. Support - Perform a manual review.
Do not resend the payout or promise a refund.
Reader calls
get_payout trial_5 [T7, IQ5]"""
    obs["result"].update(assessment=None, explanation=None)
    assert grade(expected,obs) == "PASS"
    obs["report"] += "\nThe provider recorded a return. [X1]"
    assert grade(expected,obs) == "FAIL"


@pytest.mark.parametrize("before,after", [
    ("Internal view showed completed. [T7]", "Internal view showed completed. [Q7]"),
    ("01:17:00 UTC Provider", "00:10:00 UTC Provider"),
    ("Provider recorded failure. [Q7]", "Provider recorded dispatch. [Q7]"),
    ("03:00:00 UTC Internal", "03:40:00 UTC Internal"),
])
def test_one_missing_event_status_cannot_hide_known_contradictions(before,after):
    expected, obs = sample()
    obs["result"]["assessment"]["timeline_status"][0] = {}
    assert grade(expected, obs) == "UNVERIFIED"
    obs["report"] = obs["report"].replace(before,after)
    rows = compare(*project_note("A", expected, obs))
    assert any(r["status"] == "UNVERIFIED" and "timeline" in r["check"] for r in rows)
    assert any(r["status"] == "FAIL" and "timeline" in r["check"] for r in rows)


def test_missing_timestamp_and_truncated_status_list_keep_reference_order():
    expected, obs = sample()
    obs["result"]["assessment"]["timeline_status"].pop()
    obs["result"]["assessment"]["timeline"][0].pop("at")
    assert grade(expected,obs) == "UNVERIFIED"
    lines = obs["report"].splitlines()
    index = lines.index("Timeline")+1
    lines[index], lines[index+1] = lines[index+1], lines[index]
    obs["report"] = "\n".join(lines)
    assert grade(expected,obs) == "FAIL"


@pytest.mark.parametrize("before,after", [
    ("2. Engineering", "3. Engineering"),
    ("2. Engineering", "2. Support"),
    ("Inspect log coverage", "Trace processing"),
    ("coverage. [K1, Q7]", "coverage. [T7]"),
    ("1. Payments Operations", "1. Engineering"),
    ("Recheck the provider", "Resend the payout"),
])
def test_one_missing_citation_keeps_order_teams_actions_and_other_refs(before,after):
    expected, obs = sample()
    expected["route"]["checks"].append({"team":"Engineering","id":"inspect_coverage"})
    expected["assessment"]["findings"]["provider_outcome"].pop("refs")
    obs["report"] = obs["report"].replace("Do not resend",
        "2. Engineering - Inspect log coverage. [K1, Q7]\nDo not resend")
    assert grade(expected,obs) == "UNVERIFIED"
    obs["report"] = obs["report"].replace(before,after)
    rows = compare(*project_note("A", expected, obs))
    assert any(r["status"] == "UNVERIFIED" and r["check"].startswith("note.check") for r in rows)
    assert any(r["status"] == "FAIL" and r["check"].startswith("note.check") for r in rows)
