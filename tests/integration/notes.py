"""Approved English note lines. Deliberately independent of presentation code."""

import re


RETURN = "The provider recorded a return. [P3]"
MISMATCH = "The internal status conflicts with the provider return. [P3, L1]"
GAP = "No matching return receipt appears in the covered window. [P3, WQ1]"
CHANGES = {
    "B": (
        "Provider outcome is unverified. The provider was unavailable. [U1]",
        "A status mismatch is unproven. [U1, L1]",
        "Receipt status remains unverified. [U1, WQ1]",
    ),
    "C": (
        "The provider reported that the payout failed. [P2]",
        "A status mismatch is unproven. [P2, L1]",
        "Receipt status remains unverified. [P2, WQ1]",
    ),
    "D": (RETURN, MISMATCH, "Receipt status remains unverified. [P3, WQ1]"),
    "E": (RETURN, MISMATCH, "Ingress recorded the return receipt. Processing remains unverified. [W2]"),
}
TIMELINE = [
    "2026-12-14 10:00:00 UTC  Provider recorded dispatch. [P1]",
    "2026-12-14 10:00:02 UTC  Ingress logged a completion update. [W1]",
    "2026-12-14 10:00:03 UTC  Internal view showed completed. [L1]",
    "2026-12-16 08:30:00 UTC  Provider recorded failure. [P2]",
    "2026-12-16 09:00:00 UTC  Provider recorded a return. [P3]",
    "2026-12-16 09:01:00 UTC  Ingress logged a return update. [W2]",
]
FULL = "Receipt log, complete search from 2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC. [WQ1]"
SEARCH = {
    "C": ["Receipt log, complete search from 2026-12-14 10:00:00 UTC through 2026-12-16 08:45:00 UTC. [WQ1]"],
    "D": [
        "Receipt log, partial search from 2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC. [WQ1]",
        "Coverage bounds from 2026-12-14 10:00:00 UTC through 2026-12-16 08:59:00 UTC. [WQ1]",
    ],
}
POSSIBLE = {
    "missed_update_possible": "A missed update could explain the discrepancy. The cause is unknown.",
    "processing_delay_possible": "A processing delay could explain the discrepancy. The cause is unknown.",
}
MANUAL = [
    "Evidence gathering did not complete. No financial verdict.",
    "Keep the ticket open (R02)",
    "Next checks for Support",
    "1. Support - Perform a manual review.",
]


def handoff(case):
    if case in ("B", "C"):
        return [
            "Keep the ticket open (R04)",
            "Next checks for Payments Operations",
            "1. Payments Operations - Recheck the provider. " + ("[U1]" if case == "B" else "[P2]"),
        ]
    tasks = ["Keep the ticket open (R03)", "Next checks for Payments Operations with Engineering"]
    if case in ("G", "H-explain"):
        return tasks + [
            "1. Payments Operations - Verify the return.",
            "2. Payments Operations - Verify merchant re-credit.",
            "3. Engineering - Compare delivery attempts with ingress.",
        ]
    return tasks + [
        "1. Payments Operations - Verify the return. [P3]",
        "2. Payments Operations - Verify merchant re-credit. No supporting record is in scope.",
        {"D": "3. Engineering - Inspect log coverage. [P3, WQ1]",
         "E": "3. Engineering - Trace processing. [W2]"}.get(
            case, "3. Engineering - Compare delivery attempts with ingress. [P3, WQ1]"),
    ]


def check_lines(case, stdout, result, payment):
    # Every nonempty line must have a place, including text after the call list.
    lines = [line for line in stdout.splitlines() if line]
    incomplete = case in ("H-gather", "restricted")
    revision = case if case in "ABCDEF" else "A"
    end = "08:45" if case == "C" else "10:00"
    assert lines[:1] == [f"Synthetic payout po_1042  |  As of 2026-12-16 {end}:00 UTC"]
    run = re.fullmatch(r"Run ([0-9a-f]{32})  \|  revision (.)  \|  rules 1  \|  policy 1", lines[1])
    assert run and run[2] == revision and (not result or result["run_id"] == run[1])
    stage = {"G": "rejected", "H-explain": "failed"}.get(case, "accepted")
    if incomplete:
        assert lines[2] == "Stages  |  gathering incomplete  |  explanation skipped"
        tail = MANUAL.copy()
        offset = 3
    else:
        assert lines[2] == f"Stages  |  gathering complete  |  explanation {stage}"
        assert lines[3] == "Findings"
        facts = [
            "The internal view shows completed. [L1]",
            *CHANGES.get(case, (RETURN, MISMATCH, GAP)),
            "Beneficiary credit remains unverified.",
            "Merchant re-credit remains unverified.",
        ]
        assert sorted(lines[4:10]) == sorted(facts), "unsupported finding or citation"
        offset = 10
        events = {"B": TIMELINE[1:3], "C": TIMELINE[:4], "E": TIMELINE}.get(case, TIMELINE[:5])
        tail = ["Timeline", *events, *SEARCH.get(case, [FULL])]
        plan = result and result["explanation"]
        if plan and plan["hypothesis"] != "none":
            assert plan["hypothesis"] in POSSIBLE
            tail.extend(["Possible explanation", POSSIBLE[plan["hypothesis"]]])
        elif result is None and "Possible explanation" in lines:
            assert case in ("A", "E", "F"), "unsupported hypothesis"
            choice = "processing_delay_possible" if case == "E" else "missed_update_possible"
            tail.extend(["Possible explanation", POSSIBLE[choice]])
        tail.extend(handoff(case))
    tail.append("Do not resend the payout or promise a refund.")
    calls = result["safe_call_summary"] if result else []
    if calls or case != "H-gather":
        tail.append("Reader calls")
        suffix = {
            "get_payout": "po_1042 [LQ1, L1]",
            "get_provider_history": (payment or "pid_7K2M") + " " + {
                "B": "[U1]", "C": "[PQ1, P1, P2]", "restricted": "(EACCES)",
            }.get(case, "[PQ1, P1, P2, P3]"),
            "find_webhook_receipts": (payment or "pid_7K2M") + (
                " [WQ1, W1, W2]" if case == "E" else " [WQ1, W1]"),
        }
        if incomplete:
            suffix["find_webhook_receipts"] = "pid_7K2M"
            if case == "H-gather":
                suffix["get_provider_history"] = "pid_7K2M"
        if result is None:
            assert lines.count("Reader calls") == 1
            tools = [line.partition(" ")[0] for line in lines[lines.index("Reader calls") + 1:]]
            permitted = ["get_payout", "get_provider_history", "find_webhook_receipts"]
            allowed = [permitted, [permitted[0], permitted[2], permitted[1]]]
            if case == "restricted":
                allowed.append(permitted[:2])
            assert tools in allowed, "unsupported reader lines"
        else:
            tools = [call["tool"] for call in calls]
        tail.extend(f"{tool} {suffix[tool]}" for tool in tools)
    assert lines[offset:] == tail, "unsupported, missing or misordered terminal line"
