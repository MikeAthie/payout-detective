"""Inventory of obligations, not a claim of passing tests.

The service owners retain the red/green records for individual variations.
Print this index to review them against the integration evidence.
"""

import re

# Ordered as numbered in docs/planning/acceptance.md.
CHECKS = {
    "S01": ("isolation A/B", "ambiguous mapping", "turn interruptions",
            "cleanup precedence", "single evaluation and route"),
    "S02": ("effective schemas and prompt", "fresh ID flow", "runtime failures"),
    "S03": ("L1", "mapping commits", "unresolved identity",
            "wrong scope", "bitemporal cutoff"),
    "S04": ("raw cancellation", "late or undated event", "U1 versus failure",
            "uncommitted or wrong ID", "sequence ties"),
    "S05": ("W1 with U1", "coverage gaps", "W2 partial",
            "empty versus inaccessible", "scope and repeat deliveries"),
    "S06": ("trace order and scope", "identity stop", "incomplete versus U1",
            "cutoff and duplicates"),
    "S07": ("six findings and timeline", "F02/F03/F05", "U1 with W2",
            "F04 and F07-F09", "cancellation and ties"),
    "S08": ("R01/R02", "R03 branches", "R04/R05", "policy independence",
            "route preserved after rejection"),
    "S09": ("token, order and links", "invalid plans", "hypothesis bounds",
            "rejection and evidence sets"),
    "S10": ("A report", "B report offline and live", "D/E reports",
            "safe failure output", "workspace and teardown"),
    "OS": ("containment", "read-only and effective tools", "local inference",
           "denied real open", "denial versus outage", "controls and restoration"),
}

CRITERIA = {
    f"{owner}-{number:02}": description
    for owner, cases in CHECKS.items()
    for number, description in enumerate(cases, 1)
}


def documented_ids(text):
    return re.findall(r"^- \*\*((?:S\d{2}|OS)-\d{2})\b", text, re.MULTILINE)


if __name__ == "__main__":
    for key, description in CRITERIA.items():
        print(f"{key}  {description}  docs/planning/acceptance.md")
