"""Plan targeted regressions from explicit triage of a verified P11 report.

This module never loads the grading file, modifies evidence or runs a case.
Evidence paths are relative to the campaign bound by each SHA-256.
"""
from .campaign import coverage

GROUPS = {
    "outage": ("A", "B", "H1"),
    "cutoff": ("A", "C", "adm-trace-future"),
    "receipts": ("A", "D", "E"),
    "identity": ("A", "F"),
    "openshell": ("A", "denied", "restored", "B"),
}
PROBES = ("probes", "network", "offline", "interrupt")
FIELDS = ("id", "evidence", "candidate", "case", "slot", "mode", "status")


def _case(row):
    return row["slot"] if row["mode"] == "offline" else row["case"]


def _steps(failures, components, timeout, mutations):
    modes = {r["mode"] for r in failures} - {"control"}
    order = []
    for component in components:
        if component == "report":
            variants = [_case(r) for r in failures if r["case"] == "G"]
            group = ["g-valid", *variants, *mutations, "g-render"]
            if timeout:
                group.append("H2")
            order.extend(("offline", case) for case in dict.fromkeys(group))
        elif component == "openshell":
            order.extend(("live", case) for case in GROUPS[component])
            order.extend(("control", case) for case in PROBES)
        else:
            for mode in sorted(modes):
                for case in GROUPS[component]:
                    order.append((mode if case in tuple("ABCDEF") else "offline", case))
    # Keep the A at the start of each comparison, even if an earlier group used A.
    for row in failures:
        task = row["mode"], _case(row)
        if task not in order:
            order.append(task)
    return [dict(mode=m, case=k) for m, k in order]


def _selected(report, evidence):
    by_path = {a["evidence"]: a for a in report["attempts"]}
    if len(by_path) != len(report["attempts"]) or set(evidence) - by_path.keys():
        raise ValueError("unknown or ambiguous evidence")
    return [{k: by_path[path][k] for k in FIELDS} for path in evidence]


def plan(report, evidence, *, category, owner, checks, components=(), timeout=False, mutations=()):
    """The caller confirms the cause and affected checks before any fix."""
    if not evidence or not owner or not checks or set(checks) - coverage().keys():
        raise ValueError("identify the failed evidence, owner and affected checks")
    originals = _selected(report, evidence)
    actions = {"application": "regression", "harness": "regression", "infrastructure": "regression",
               "grader": "regrade", "missing": "UNVERIFIED"}
    action = actions.get(category)
    if not action or any(r["status"] != ("UNVERIFIED" if category == "missing" else "FAIL")
                         for r in originals):
        raise ValueError("triage must match the original status")
    steps = []
    if action == "regression":
        if not components or set(components) - GROUPS.keys() - {"report"}:
            raise ValueError("identify the affected comparison groups")
        steps = _steps(originals, components, timeout, mutations)
    return dict(category=category, action=action, owner=owner, checks=list(checks),
                original_sha256=report["campaign_sha256"], answer_sha256=report.get("answer_sha256"),
                originals=originals, steps=steps)


def link(work, after, *, failing_test, fix_revision, passing_test):
    """Link a sealed, targeted run. Preserve every failure, including retries."""
    if work["action"] != "regression" or not all((failing_test, fix_revision, passing_test)):
        raise ValueError("link only reproduced defects with red and green test evidence")
    if after["campaign_sha256"] == work["original_sha256"]:
        raise ValueError("targeted results need a separate seal")
    if after.get("answer_sha256") != work["answer_sha256"]:
        raise ValueError("the answer file changed")
    attempts = sorted(after["attempts"], key=lambda r: r.get("started", ""))
    reruns = _selected(after, [row["evidence"] for row in attempts])
    if (fix_revision in {r["candidate"] for r in work["originals"]}
            or {r["candidate"] for r in reruns} != {fix_revision}):
        raise ValueError("rerun the group together on the corrected build")
    for mode in {step["mode"] for step in work["steps"]}:
        expected = [s["case"] for s in work["steps"] if s["mode"] == mode]
        observed = [_case(r) for r in attempts if r["mode"] == mode and not r.get("retry")]
        if observed != expected:
            raise ValueError("incomplete or out-of-order comparison group")
    return dict(**work, phase="post-disclosure", failing_test=failing_test,
                fix_revision=fix_revision, passing_test=passing_test,
                new_sha256=after["campaign_sha256"], reruns=reruns,
                unresolved=[r["id"] for r in reruns if r["status"] != "PASS"])


def regrade(work, corrected, *, version, controls):
    """A grader correction requires the same sealed evidence and answer file."""
    if (work["action"] != "regrade" or not version or not controls
            or corrected["campaign_sha256"] != work["original_sha256"]
            or corrected.get("answer_sha256") != work["answer_sha256"]):
        raise ValueError("invalid correction or changed inputs")
    rescored = _selected(corrected, [r["evidence"] for r in work["originals"]])
    for old, new in zip(work["originals"], rescored, strict=True):
        if any(old[k] != new[k] for k in FIELDS if k != "status"):
            raise ValueError("original attempt identity changed")
    return dict(**work, grader_version=version, controls=controls, rescored=rescored)
