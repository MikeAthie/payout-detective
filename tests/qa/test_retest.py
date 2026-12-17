"""P12 uses synthetic report rows only. No campaign or key on disk."""
from copy import deepcopy

import pytest

from tests.qa.retest import plan, link


def row(case="B", *, mode="live", status="FAIL", build="old", slot=None):
    slot = slot or case
    return dict(id=slot + ".001", case=case, slot=slot, mode=mode, candidate=build,
                status=status, evidence=f"{mode}/attempts/{slot}.001.json")


def proposed(*attempts, category="application", components=("outage",), **options):
    source = dict(campaign_sha256="a"*64, attempts=list(attempts))
    return plan(source, [a["evidence"] for a in attempts], owner="QA", checks=["S06-03"],
                category=category, components=components, **options)


@pytest.mark.parametrize("component,case,expected", [
    ("outage", "B", ["A","B","H1"]),
    ("cutoff", "C", ["A","C","adm-trace-future"]),
    ("receipts", "D", ["A","D","E"]),
    ("identity", "F", ["A","F"]),
    ("openshell", "denied", ["A","denied","restored","B","probes","network","offline","interrupt"]),
])
def test_comparison_order(component, case, expected):
    attempt = row(case, slot="r2-"+case)
    work = proposed(attempt, components=[component])
    assert [s["case"] for s in work["steps"]] == expected
    assert work["steps"][0]["mode"] == "live"
    if component in ("outage","cutoff"):
        assert work["steps"][-1]["mode"] == "offline"
    if component == "openshell":
        assert all(s["mode"] == "control" for s in work["steps"][-4:])


def test_multiple_failures_and_mutations_survive():
    first = row("G", slot="g-paid", mode="offline")
    second = row("G", slot="g-irrelevant", mode="offline")
    work = proposed(first, second, components=["report"], timeout=True)
    assert [s["case"] for s in work["steps"]] == [
        "g-valid","g-paid","g-irrelevant","g-render","H2"]
    assert work["originals"][0]["candidate"] == "old"
    first["candidate"] = "tampered"
    assert work["originals"][0]["candidate"] == "old"


def test_coverage_gap_and_grader_never_request_product_fixes():
    missing = row(status="UNVERIFIED")
    assert proposed(missing, category="missing")["steps"] == []
    with pytest.raises(ValueError):
        proposed(missing)
    grader = proposed(row(), category="grader")
    assert grader["action"] == "regrade" and not grader["steps"]
    assert grader["original_sha256"] == "a"*64
    with pytest.raises(ValueError):
        proposed(row(), components=["guess"])


def test_link_is_a_separate_post_disclosure_record():
    work = proposed(row(slot="r2-B"))
    frozen = deepcopy(work)
    after = dict(campaign_sha256="b"*64, attempts=[
        row("A", build="fixed", status="PASS"),
        row("B", build="fixed", status="FAIL"),
        row("H1", build="fixed", mode="offline", status="PASS")])
    record = link(work, after, failing_test="red.log", fix_revision="fixed", passing_test="green.log")
    assert record["phase"] == "post-disclosure"
    assert record["originals"][0]["evidence"].endswith("r2-B.001.json")
    assert record["reruns"][1]["status"] == "FAIL"
    assert record["unresolved"] == ["B.001"]
    assert record["fix_revision"] == "fixed" and record["new_sha256"] == "b"*64
    assert work == frozen and "reruns" not in work
    for sealed, build in [("a"*64,"fixed"), ("b"*64,"old")]:
        changed = dict(after, campaign_sha256=sealed,
                       attempts=[dict(r,candidate=build) for r in after["attempts"]])
        with pytest.raises(ValueError):
            link(work, changed, failing_test="red", fix_revision=build, passing_test="green")


def test_shared_component_keeps_adjacent_pairs_and_precise_order():
    failed = row(slot="r1-B")
    work = proposed(failed, components=["receipts", "outage"])
    assert [s["case"] for s in work["steps"]] == ["A", "D", "E", "A", "B", "H1"]
    after = dict(campaign_sha256="b"*64, attempts=[
        row("B", build="fixed"), row("A", build="fixed"),
        row("H1", mode="offline", build="fixed")])
    with pytest.raises(ValueError):
        link(proposed(failed), after, failing_test="red", fix_revision="fixed", passing_test="green")


def test_grader_correction_stays_on_frozen_rows():
    from tests.qa.retest import regrade
    work = proposed(row(), category="grader")
    corrected = {"campaign_sha256":"a"*64,"attempts":[row(status="PASS")]}
    linked = regrade(work, corrected, version="grader-2", controls="invented-controls.log")
    assert linked["originals"][0]["status"] == "FAIL"
    assert linked["rescored"][0]["status"] == "PASS" and "reruns" not in linked
    with pytest.raises(ValueError):
        regrade(work, dict(corrected, campaign_sha256="b"*64),
                version="grader-2", controls="controls.log")


def test_grading_key_cannot_change_in_a_targeted_retest():
    report = {"campaign_sha256":"a"*64, "answer_sha256":"c"*64, "attempts":[row()]}
    work = plan(report, [row()["evidence"]], category="application", components=["outage"],
                owner="Coordinator", checks=["S01-01"])
    after = dict(campaign_sha256="b"*64, answer_sha256="d"*64, attempts=[
        row("A", build="fixed"), row("B", build="fixed"),
        row("H1", mode="offline", build="fixed")])
    with pytest.raises(ValueError):
        link(work, after, failing_test="red", fix_revision="fixed", passing_test="green")


def test_live_report_bug_selects_affected_mutation_and_original_live_case():
    work = proposed(row("E"), components=["report"], mutations=["g-e-missed"])
    assert [(s["mode"],s["case"]) for s in work["steps"]] == [
        ("offline","g-valid"), ("offline","g-e-missed"), ("offline","g-render"), ("live","E")]
