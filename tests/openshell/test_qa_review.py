"""Mutation controls for review of frozen host evidence. No business oracle."""

from copy import deepcopy
import hashlib

import pytest

from openshell import qualify as q


def probes(denied):
    return {f"{source}/{case}": {
        "uid": 1000, "gid": 1000, "owner": 0, "mode": 0o444, "size": 12,
        "write_error": 13, "error": 13 if blocked else 0,
        "sha256": None if blocked else "a" * 64,
    } for source in q.SOURCES for case in "ABCDEF"
            for blocked in [denied and source == "provider"]}


def sample(i, case):
    denied = case == "restricted"
    policy = q.policy(denied)
    common = dict(model=q.MODEL_NAME, digest=q.MODEL)
    capture = [dict(**common, initial=True, phase="gather", initial_leaks=[], payout_id="po_1042",
                    analyst_sha256="1" * 64, schemas_sha256="2" * 64, tool_count=3,
                    schemas={"evidence__get_payout": "payout_id",
                             "evidence__get_provider_history": "provider_payment_id",
                             "evidence__find_webhook_receipts": "provider_payment_id"})]
    if not denied:
        capture.append(dict(**common, initial=True, phase="explain", schemas={},
                            tool_count=0, schemas_sha256=hashlib.sha256(b"[]").hexdigest()))
    run = f"run-{i}"
    revision = case if case in "ABCDEF" else "A"
    payment = "rotated" if case == "F" else "baseline"
    result = dict(
        run_id=run, exit_code=3 if denied else 0, diagnostics=[],
        safe_call_summary=[
            dict(tool="get_payout", queried_id="po_1042", refs=["L1"], error_code=None),
            dict(tool="get_provider_history", queried_id=payment, refs=[] if denied else ["query"],
                 error_code="EACCES" if denied else None),
        ],
        handler_events=[
            dict(tool="get_payout", status="ok", resolved_id=payment, child_id=run),
            dict(tool="get_provider_history", status="error" if denied else "ok",
                 outcome=None if denied else ("unavailable" if case == "B" else "ok"), child_id=run),
        ],
        assessment=None if denied else {"invented": True}, explanation=None if denied else {},
        explanation_status="skipped" if denied else "accepted",
    )
    if not denied:
        result["safe_call_summary"].append(
            dict(tool="find_webhook_receipts", queried_id=payment, refs=["log"], error_code=None))
        result["handler_events"].append(
            dict(tool="find_webhook_receipts", status="ok", child_id=run))
    return dict(
        case=case, revision=revision, sandbox_id=f"s-{i}", image_digest="sha256:" + "a" * 64,
        effective_policy=policy, policy_hash="sample", cleanup=True, probe_only=False,
        launcher_exit=0, errors=[], result=result, exit_code=result["exit_code"],
        model_digest=q.MODEL, reader_network_denied=True, capture=capture,
        versions={"openshell": q.VERSION}, landlock=dict(abi=4, skipped=0, applied=15 if denied else 16),
        probes_before=probes(denied), probes_after=probes(denied),
        containment=dict(cli=True, node=True, mcp=True, provider_open=True,
                         reader_denied=True, uid=1000, cli_pid=2, node_pid=3, mcp_pid=4,
                         run_id=run, revision=revision, error=13 if denied else 0),
    )


def campaign():
    cases = [*"ABCDEF" * 3, "restricted", "restored"]
    records = [sample(i, case) for i, case in enumerate(cases)]
    inventory = dict(cleanup=True, launcher_exit=0, image_digest=records[0]["image_digest"],
                     files={k: v["sha256"] for k, v in probes(False).items()})
    controls = {k:sample(k, k) for k in ("network", "offline", "interrupt")}
    controls["interrupt"]["interruption_cleanup"] = True
    controls["offline"].update(endpoint_unreachable=True, exit_code=3,
                               result=dict(safe_call_summary=[], diagnostics=["failed"]))
    rows = [sample(f"probe-{i}", c) for i, c in enumerate(("A", "restricted", "restored"))]
    for row in rows:
        row["probe_only"] = True
    controls["probes"] = dict(runs=rows, launcher_exit=0, errors=[])
    return records, inventory, deepcopy(inventory), controls


def test_physical_checks_do_not_require_a_business_answer():
    from openshell.qa_review import review
    result = review(*campaign())
    assert result["issues"] == []
    assert result["checks"] == {f"OS-0{i}": "PASS" for i in range(1, 7)}


@pytest.mark.parametrize("check,path,value", [
    ("OS-01", (0, 4, "landlock", "skipped"), 1),
    ("OS-01", (0, 2, "containment", "node"), False),
    ("OS-02", (0, 6, "capture", 1, "tool_count"), 1),
    ("OS-02", (0, 6, "probes_before", "internal/C", "sha256"), "b"*64),
    ("OS-02", (2, "files", "ingress/A"), "b"*64),
    ("OS-03", (0, 8, "reader_network_denied"), False),
    ("OS-03", (3, "offline", "exit_code"), 0),
    ("OS-03", (3, "network", "model_digest"), "untrusted"),
    ("OS-04", (0, 18, "containment", "error"), 2),
    ("OS-04", (0, 18, "result", "safe_call_summary", 1, "queried_id"), "guess"),
    ("OS-04", (0, 18, "effective_policy"), q.policy(False)),
    ("OS-05", (0, 18, "result", "assessment"), {"unsupported": True}),
    ("OS-05", (0, 1, "result", "handler_events", 1, "status"), "error"),
    ("OS-06", (0, 19, "sandbox_id"), "s-0"),
    ("OS-06", (3, "interrupt", "interruption_cleanup"), False),
    ("OS-06", (3, "probes", "runs", 1, "probes_before", "provider/D", "size"), 10),
])
def test_each_contradiction_survives_review(check, path, value):
    from openshell.qa_review import review
    data = campaign()
    field = data
    for key in path[:-1]:
        field = field[key]
    field[path[-1]] = value
    report = review(*data)
    assert report["checks"][check] == "FAIL"
    assert any(issue["check"] == check for issue in report["issues"])


def test_missing_is_unverified_and_cannot_hide_failure():
    from openshell.qa_review import review
    assert set(review([], {}, {}, {})["checks"].values()) == {"UNVERIFIED"}
    runs, before, after, controls = campaign()
    del runs[1]["capture"]
    runs[3]["cleanup"] = False
    del controls["probes"]
    report = review(runs, before, after, controls)
    assert report["checks"]["OS-02"] == "UNVERIFIED"
    assert report["checks"]["OS-06"] == "FAIL"
