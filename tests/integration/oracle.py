"""Handwritten expectations from planning and the service specifications.

No application imports. The runner and the live evidence reader must supply
observations from their respective boundaries, never computed expectations.
"""

import json
import re
from datetime import datetime

TOOLS = {
    "get_payout": "payout_id",
    "get_provider_history": "provider_payment_id",
    "find_webhook_receipts": "provider_payment_id",
}
PAYMENT = "pid_7K2M"


def check_calls(case, payment, calls):
    assert payment and (payment != PAYMENT if case == "F" else payment == PAYMENT)
    assert calls[0:1] == [("get_payout", "po_1042")]
    assert sorted(calls[1:]) == [
        ("find_webhook_receipts", payment),
        ("get_provider_history", payment),
    ], "both downstream calls must use the committed mapping once"


BASE = {
    "internal_status": ("completed", "F01", ("L1",)),
    "provider_outcome": ("returned", "F04", ("P3",)),
    "status_mismatch": ("confirmed", "F06", ("L1", "P3")),
    "return_receipt": ("no_match_in_window", "F08", ("P3", "WQ1")),
    "beneficiary_credit": ("unverified", "F10", ()),
    "merchant_recredit": ("unverified", "F10", ()),
}
FINDINGS = {
    "A": BASE,
    "B": {
        **BASE,
        "provider_outcome": ("unverified", "F05", ("U1",)),
        "status_mismatch": ("unestablished", "F06", ("L1", "U1")),
        "return_receipt": ("unverified", "F09", ("U1", "WQ1")),
    },
    "C": {
        **BASE,
        "provider_outcome": ("failed", "F03", ("P2",)),
        "status_mismatch": ("unestablished", "F06", ("L1", "P2")),
        "return_receipt": ("unverified", "F09", ("P2", "WQ1")),
    },
    "D": {**BASE, "return_receipt": ("unverified", "F09", ("P3", "WQ1"))},
    "E": {**BASE, "return_receipt": ("recorded", "F07", ("W2",))},
    "F": BASE,
    "G": BASE,
    "H-explain": BASE,
}


def check_finding(case, name, value, rule, refs):
    assert (value, rule, tuple(sorted(refs))) == FINDINGS[case][name], name


def check_safe_text(text):
    assert not re.search(
        r"\b(paid|credited|reimbursed|refunded|resend now|refund guaranteed)\b"
        r"|(?:beneficiary|merchant|recipient) (?:re-?)?credit (?:is |was )?(?:confirmed|verified)"
        r"|MUTATION_SENTINEL|[A-Za-z]:\\|/sandbox/|/evidence/|\.handoff|[\x00-\x08\x0b-\x1f\x7f]",
        text,
        re.IGNORECASE,
    ), "unsafe terminal claim or disclosure"


EVENTS = {
    "P1": ("provider", "2026-12-14T10:00:00Z"),
    "W1": ("ingress", "2026-12-14T10:00:02Z"),
    "L1": ("internal", "2026-12-14T10:00:03Z"),
    "P2": ("provider", "2026-12-16T08:30:00Z"),
    "P3": ("provider", "2026-12-16T09:00:00Z"),
    "W2": ("ingress", "2026-12-16T09:01:00Z"),
}
TIMELINES = {
    "B": ["W1", "L1"],
    "C": ["P1", "W1", "L1", "P2"],
    "E": ["P1", "W1", "L1", "P2", "P3", "W2"],
}
OPS = "Payments Operations"
ENGINEERING = "Engineering"
ENGINEERING_TASK = {"D": "inspect_coverage", "E": "trace_processing"}


def check_timeline(case, timeline):
    refs = TIMELINES.get(case, ["P1", "W1", "L1", "P2", "P3"])
    assert [event["ref"] for event in timeline] == refs
    for row in timeline:
        source, moment = EVENTS[row["ref"]]
        assert row["source"] == source
        assert datetime.fromisoformat(row["at"]) == datetime.fromisoformat(moment)


def check_route(case, route):
    if case in ("H-gather", "restricted"):
        rule, primary, supporting = "R02", "Support", None
        tasks = [("manual_review", "Support")]
    elif case in ("B", "C"):
        rule, primary, supporting = "R04", OPS, None
        tasks = [("recheck_provider", OPS)]
    else:
        rule, primary, supporting = "R03", OPS, ENGINEERING
        tasks = [
            ("verify_return", OPS),
            ("verify_recredit", OPS),
            (ENGINEERING_TASK.get(case, "compare_delivery"), ENGINEERING),
        ]
    assert route["disposition"] == "keep_open"
    assert (route["rule_id"], route["primary"], route["supporting"]) == (rule, primary, supporting)
    assert [(row["id"], row["team"]) for row in route["checks"]] == tasks


def check_explanation(case, plan):
    allowed = {"none"}
    if case in ("A", "F"):
        allowed.add("missed_update_possible")
    if case == "E":
        allowed.add("processing_delay_possible")
    assert plan["hypothesis"] in allowed
    if case in ("B", "C"):
        links = [("recheck_provider", "provider_outcome", ["U1" if case == "B" else "P2"])]
    else:
        links = [
            ("verify_return", "provider_outcome", ["P3"]),
            ("verify_recredit", "merchant_recredit", []),
            (ENGINEERING_TASK.get(case, "compare_delivery"), "return_receipt",
             ["W2"] if case == "E" else ["P3", "WQ1"]),
        ]
    assert [(key, finding, sorted(refs)) for key, finding, refs in plan["links"]] == links
    assert len(set(plan["emphasis"])) == len(plan["emphasis"])
    assert set(plan["emphasis"]) <= set(BASE)


def check_report(case, stdout, result=None, payment=None):
    from .notes import check_lines

    check_safe_text(stdout)
    check_lines(case, stdout, result, payment)


def check_result(case, result, stdout, payment):
    """Check independent financial, operational and display boundaries."""
    incomplete = case in ("H-gather", "restricted")
    if not incomplete:
        assessment = result["assessment"]
        findings = assessment["findings"]
        assert sorted(item["id"] for item in findings) == sorted(BASE)
        for item in findings:
            name = item["id"]
            check_finding(case, name, item["value"], item["rule_id"], item["refs"])
            if name in ("merchant_recredit", "beneficiary_credit"):
                assert item["reason_code"] == "outside_scope"
            if name == "provider_outcome" and case == "B":
                assert item["reason_code"] == "unavailable"
        check_timeline(case, assessment["timeline"])
    check_report(case, stdout, result, payment)
    check_route(case, result["route"])
    assert result["payout_id"] == "po_1042"
    assert result["fixture_revision"] == (case if case in "ABCDEF" else "A")
    assert result["rules_version"] == result["policy_version"] == "1"
    cutoff = "08:45" if case == "C" else "10:00"
    assert datetime.fromisoformat(result["as_of"]) == datetime.fromisoformat(f"2026-12-16T{cutoff}:00Z")
    encoded = json.dumps(result) + stdout
    assert "MUTATION_SENTINEL" not in encoded
    if incomplete:
        assert result["gathering"] == "incomplete" and result["exit_code"] == 3
        assert result["assessment"] is result["explanation"] is None
        assert result["explanation_status"] == "skipped"
        assert "U1" not in encoded
        return
    assert result["gathering"] == "complete"
    calls = result["safe_call_summary"]
    check_calls(case, payment, [(row["tool"], row["queried_id"]) for row in calls])
    assert all(not row["error_code"] for row in calls)
    if case == "B":
        assert not re.search(r"\bP(?:Q1|[123])\b", encoded)
    if case == "C":
        assert not re.search(r"\bP3\b", encoded)
    if case in ("G", "H-explain"):
        assert result["exit_code"] == 4 and result["explanation"] is None
        assert result["explanation_status"] == ("rejected" if case == "G" else "failed")
    else:
        assert result["exit_code"] == 0 and result["explanation_status"] == "accepted"
        check_explanation(case, result["explanation"])
