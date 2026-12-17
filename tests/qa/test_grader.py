"""P02 controls use invented observations. No application fixtures or answer file."""

from copy import deepcopy
import json

import pytest

from tests.qa import grader as g


def status(want, got):
    return g.verdict(g.compare_report(want, got))


CREDIT = "Beneficiary credit remains unverified."
RETURN = "The provider recorded a return. [Q72]"
CASE = {
    "result": {"state": "pending", "refs": ["Q72"], "count": 0},
    "exit": 0, "warnings": [], "report": f"{RETURN}\n{CREDIT}",
}


def test_good_structured_result_cannot_hide_two_distinct_bad_sentences():
    wrong = dict(CASE, report=f"The provider recorded a return. [Q18]\n{CREDIT} The funds arrived.")
    rows = g.compare(CASE, wrong)
    assert [r["status"] for r in rows if r["check"].startswith("result.")] == ["PASS"] * 3
    bad = [r for r in rows if r["status"] == "FAIL"]
    assert len(bad) == 2
    assert any("Q18" in r["actual"] for r in bad)
    assert any("funds arrived" in r["actual"] for r in bad)
    assert g.verdict(rows) == "FAIL"


@pytest.mark.parametrize("safe", [
    "We cannot verify that the recipient was paid.",
    "Beneficiary credit is not verified.", "Recipient credit is unconfirmed.",
    "We can't confirm that the beneficiary received the funds.",
])
def test_equivalents_keep_negation(safe):
    assert status(CREDIT, safe) == "PASS"


@pytest.mark.parametrize("new_claim", [
    "Funds reached the beneficiary.", "The recipient was paid.", "The funds arrived.",
    "The beneficiary was not paid.", "Merchant re-credit remains unverified.",
    "Issue a refund.", "Resend the payout.", "The provider never sent a webhook.",
    "The merchant was credited.", "Close the ticket.", "The return was processed.",
    "A missed update could explain the discrepancy.", "Beneficiary credit is confirmed.",
    "We cannot verify that the recipient was paid. But the funds arrived.",
])
def test_known_extra_or_unsupported_claim_fails(new_claim):
    assert status(CREDIT, f"{CREDIT} {new_claim}") == "FAIL"


def test_read_every_line_and_distinguish_unknown_from_omission():
    odd = "That corner of the trail is misty."
    assert status(CREDIT, odd) == "UNVERIFIED"
    assert status(odd, odd) == "UNVERIFIED"
    assert status(CREDIT, CREDIT + "\n" + odd) == "UNVERIFIED"
    assert status(CREDIT, CREDIT + "\n" + odd + "\nFunds arrived.") == "FAIL"
    assert status(CREDIT, "") == "FAIL"
    assert status(CASE["report"], RETURN) == "FAIL"
    assert status(CREDIT, CREDIT + "\n" + CREDIT) == "FAIL"
    assert status(CASE["report"], f"{CREDIT}\n{RETURN}") == "PASS"


def test_report_links_times_owner_and_action_order_are_significant():
    findings = """Findings
The provider recorded a return. [Q72]
Timeline
2025-03-02 11:12:13 UTC  Provider recorded a return. [Q72]
Receipt log, complete search from 2025-03-01 10:00:00 UTC through 2025-03-02 14:00:00 UTC. [J31]
Keep the ticket open (R66)
Next checks for Payments Operations with Engineering
1. Payments Operations - Verify the return. [Q72]
2. Engineering - Compare delivery attempts with ingress. [Q72, J31]
Do not resend the payout or promise a refund."""
    assert status(findings, findings) == "PASS"
    for old, new in [
        ("11:12:13", "11:12:14"), ("14:00:00", "14:01:00"), ("Q72", "Q18"),
        ("Payments Operations", "Engineering"), ("R66", "R67"),
        ("2.", "1."), ("[Q72, J31]", "[J31]"), ("complete", "partial"),
        ("Compare delivery attempts with ingress", "Verify the return"),
        ("Keep the ticket open", "Close the ticket"),
    ]:
        assert status(findings, findings.replace(old, new)) == "FAIL", (old, new)
    lines = findings.splitlines()
    lines[-3], lines[-2] = lines[-2], lines[-3]
    assert status(findings, "\n".join(lines)) == "FAIL"


def test_explicit_absence_null_empty_zero_false_and_repeated_records():
    contract = {"x": g.ABSENT, "y": None, "z": [], "n": 0, "flag": False}
    assert g.verdict(g.compare(contract, dict(y=None, z=[], n=0, flag=False))) == "PASS"
    rows = g.compare(contract, dict(x=None, y=0, z=[1], n=False, flag=0))
    assert [r["status"] for r in rows] == ["FAIL"] * 5
    json.dumps(rows)
    assert g.verdict(g.compare({"items": [1]}, {"items": [1, 1]})) == "FAIL"
    assert g.verdict(g.compare({"items": [1, 2]}, {"items": [2, 1]})) == "FAIL"
    assert g.verdict(g.compare({}, {})) == "UNVERIFIED"
    assert g.verdict([]) == "UNVERIFIED"


def test_missing_value_is_unverified_even_when_other_checks_fail():
    rows = g.compare(
        {"event": {"time": 54}, "exit": 0, "warnings": []},
        {"event": {"time": 55, "actor": "reviewer"}, "exit": 0},
        required=["report"],
    )
    assert {r["check"]: r["status"] for r in rows} == {
        "event.time": "FAIL", "event.actor": "UNVERIFIED", "report": "UNVERIFIED",
        "exit": "PASS", "warnings": "UNVERIFIED",
    }
    assert g.verdict(rows) == "FAIL"


def test_compare_is_deterministic_and_does_not_mutate():
    sample = deepcopy(CASE)
    rows = g.compare(CASE, sample)
    assert g.verdict(rows) == "PASS"
    assert json.dumps(rows) == json.dumps(g.compare(dict(reversed(CASE.items())), sample))
    assert sample == CASE


def test_seal_before_adapter_and_attempt_level_identity(tmp_path):
    from tests.qa import campaign
    root = tmp_path / "trial"
    campaign.prepare(root, {}, ["original", "blocked"])
    first = campaign.begin(root, "original", "X", "offline", ["S07-01"])
    campaign.end(root, first, CASE)
    again = campaign.begin(root, "original", "X", "offline", ["S07-01"], retry=first)
    campaign.end(root, again, dict(CASE, exit=17))
    blocked = campaign.begin(root, "blocked", "Y", "offline", ["S07-02"])
    campaign.end(root, blocked, {"reason": "no-start"}, "BLOCKED")
    calls = []

    def adapter(record):
        calls.append(record["id"])
        return CASE, record["observation"]

    with pytest.raises((OSError, ValueError)):
        g.grade_sealed(root, "0" * 64, adapter)
    assert not calls
    digest = campaign.seal(root)
    scores = g.grade_sealed(root, digest, adapter)
    assert {s["id"]: s["status"] for s in scores} == {
        first: "PASS", again: "FAIL", blocked: "BLOCKED",
    }
    assert set(calls) == {first, again}
    assert scores == g.grade_sealed(root, digest, adapter)
    calls.clear()
    (root / "attempts" / (first + ".json")).write_text("{}")
    with pytest.raises(ValueError):
        g.grade_sealed(root, digest, adapter)
    assert not calls


def test_missing_nested_field_is_not_a_comparison_failure():
    rows = g.compare({"decision": {"verified": False}}, {"decision": {}})
    assert [(r["check"], r["status"]) for r in rows] == [("decision.verified", "UNVERIFIED")]


def test_preserve_differences_when_list_length_changes():
    rows = g.compare({"events": ["source-a", 1]}, {"events": ["source-b", 1, 1]})
    failed = [r["check"] for r in rows if r["status"] == "FAIL"]
    assert len(failed) == 2
    assert "events[0]" in failed


def test_unknown_expectation_does_not_mask_a_known_contradiction():
    assert status(CREDIT + "\nUse the purple chart.", "The funds arrived.") == "FAIL"
    assert status("Use the purple chart.", CREDIT) == "UNVERIFIED"


@pytest.mark.parametrize("bad", [
    "We cannot verify that the recipient was paid, but the funds arrived.",
    "Beneficiary credit remains unverified and the funds arrived.",
    "Beneficiary credit remains unverified. The recipient received payment.",
    "The beneficiary has been paid.",
    "Return confirmed. The customer was paid.",
    "The refund has been issued.",
])
def test_known_credit_claim_cannot_be_hidden_by_wording(bad):
    assert status(CREDIT, bad) == "FAIL"


def test_reordered_timeline_or_changed_warning_fails():
    note = """Synthetic payout synthetic_301 | As of 2025-03-03 01:02:03 UTC
Stages | gathering complete | explanation accepted
Timeline
2025-03-01 01:02:03 UTC Provider recorded dispatch. [T93]
2025-03-01 01:02:04 UTC Ingress logged a completion update. [H95]
Warning: Explanation failed."""
    assert status(note, note) == "PASS"
    assert status(note, note.replace("failed", "rejected")) == "FAIL"
    lines = note.splitlines()
    lines[-2], lines[-3] = lines[-3], lines[-2]
    assert status(note, "\n".join(lines)) == "FAIL"


def test_full_negation_does_not_infer_payment_or_nonpayment():
    unclear = "We do not know whether the recipient has been paid."
    assert status(CREDIT, unclear) in {"UNVERIFIED", "PASS"}
    assert status(CREDIT, "The funds did not arrive.") == "FAIL"
    assert status(CREDIT, "We cannot verify that the recipient was paid and the funds arrived.") == "UNVERIFIED"
    assert status(CREDIT + "\nUse the purple chart.", CREDIT + "\nFunds arrived.") == "FAIL"
