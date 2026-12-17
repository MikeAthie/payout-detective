"""Fault tests for the sanitized evidence verifier. These never qualify a run."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

EMPTY_TOOLS = hashlib.sha256(b"[]").hexdigest()


def summary(denied=False):
    def call(name, argument, refs, error=None):
        return dict(tool=name, queried_id=argument, refs=refs, error_code=error)

    calls = [
        call("get_payout", "po_1042", ["LQ1", "L1"]),
        call("get_provider_history", "pid_7K2M", [] if denied else ["PQ1", "P1", "P2", "P3"],
             "EACCES" if denied else None),
    ]
    if not denied:
        calls.append(call("find_webhook_receipts", "pid_7K2M", ["WQ1", "W1"]))
    events = [
        dict(child_id="a" * 32, sequence=i, tool=c["tool"],
             started_at=f"2026-12-17T10:00:0{i}Z", retrieved_at=f"2026-12-17T10:00:0{i}Z",
             status="error" if c["error_code"] else "ok",
             outcome=None if c["error_code"] else "ok")
        for i, c in enumerate(calls, 1)
    ]
    return dict(payout_id="po_1042", safe_call_summary=calls, handler_events=events)


@pytest.mark.parametrize("fault", ["other_child", "wrong_id", "no_commit", "omitted", "cached", "U1", "ENOENT"])
def test_actual_handler_evidence(fault):
    from .live import check_handlers

    denied = fault in ("cached", "U1", "ENOENT", "omitted")
    result = summary(denied)
    case = "restricted" if denied else "A"
    check_handlers(case, result, "pid_7K2M")
    calls, events = result["safe_call_summary"], result["handler_events"]
    if fault == "other_child":
        events[1]["child_id"] = "b" * 32
    if fault == "wrong_id":
        calls[1]["queried_id"] = "pid_wrong"
    if fault == "no_commit":
        events[0]["retrieved_at"] = events[-1]["started_at"]
    if fault == "omitted":
        calls.pop()
        events.pop()
    if fault == "cached":
        calls[1]["refs"] = ["P3"]
    if fault == "U1":
        events[1]["outcome"] = "unavailable"
        calls[1]["refs"] = ["U1"]
    if fault == "ENOENT":
        calls[1]["error_code"] = "ENOENT"
    with pytest.raises(AssertionError):
        check_handlers(case, result, "pid_7K2M")


def test_b_requires_real_successful_u1():
    from .live import check_handlers

    result = summary()
    calls, events = result["safe_call_summary"], result["handler_events"]
    calls[1]["refs"] = ["U1"]
    events[1]["outcome"] = "unavailable"
    check_handlers("B", result, "pid_7K2M")
    events[1]["status"] = "error"
    with pytest.raises(AssertionError):
        check_handlers("B", result, "pid_7K2M")


@pytest.mark.parametrize("fault", ["same", "grant", "skipped", "mode", "missing", "startup", "ordinary", "writable"])
def test_policy_and_probe_pair(fault):
    from .live import check_pair

    policy = json.loads((Path(__file__).resolve().parents[2] / "openshell/policy.yaml").read_text())
    fs = policy["filesystem_policy"]
    # The OpenShell Docker driver adds three CA grants after validation.
    count = len(fs["read_only"]) + len(fs["read_write"]) + 3
    good = {
        "effective_policy": policy, "landlock": {"abi": 3, "applied": count, "skipped": 0},
        "probe": dict(uid=1000, gid=1000, mode=0o444, owner=0, size=12, error=0, sha256="c"*64, write_error=13),
    }
    denied = deepcopy(good)
    denied["probe"].update(error=13, sha256=None)
    denied["effective_policy"]["filesystem_policy"]["read_only"].remove("/evidence/provider")
    denied["landlock"]["applied"] -= 1
    check_pair(good, denied)
    if fault == "same":
        denied["effective_policy"] = policy
    if fault == "grant":
        for row in (good, denied):
            row["effective_policy"]["filesystem_policy"]["read_only"].append("/evidence")
            row["landlock"]["applied"] += 1
    if fault == "skipped":
        denied["landlock"]["skipped"] = 1
    if fault == "mode":
        denied["probe"]["mode"] = 0o400
    if fault == "missing":
        denied["probe"]["error"] = 2
    if fault == "startup":
        denied["landlock"]["applied"] = 0
    if fault == "writable":
        denied["probe"]["write_error"] = 0
    if fault == "ordinary":
        for row in (good, denied):
            row["probe"]["mode"] = 0o400
    with pytest.raises(AssertionError):
        check_pair(good, denied)


@pytest.mark.parametrize("kind", ["scripted", "offline", "transcript"])
def test_non_live_provenance_is_insufficient(kind):
    from .live import review

    with pytest.raises(AssertionError, match="provenance"):
        review({"kind": kind})


@pytest.mark.parametrize("fault", ["hint", "extra", "wrong_arg", "missing", "explain_tool", "no_explain"])
def test_effective_model_capture(fault):
    from .live import check_capture

    schemas = {
        "get_payout": ["payout_id"],
        "get_provider_history": ["provider_payment_id"],
        "find_webhook_receipts": ["provider_payment_id"],
    }
    capture = {
        "prompt_sha256": "e" * 64, "payout_id": "po_1042",
        "initial_leaks": [], "gather": [schemas], "explain": [{}],
    }
    check_capture(capture, denied=False)
    check_capture({**capture, "explain": []}, denied=True)
    if fault == "hint":
        capture["initial_leaks"] = ["provider_id"]
    if fault == "extra":
        capture["gather"].append({**schemas, "session_status": []})
    if fault == "wrong_arg":
        schemas["get_payout"].append("as_of")
    if fault == "missing":
        del schemas["get_provider_history"]
    if fault == "explain_tool":
        capture["explain"] = [schemas]
    if fault == "no_explain":
        capture["explain"] = []
    with pytest.raises(AssertionError):
        check_capture(capture, denied=False)


def test_restoration_required():
    from .live import review

    runs = [{"case": name} for name in ("A", "F", "B", "restricted")]
    with pytest.raises(AssertionError, match="restored"):
        review({"kind": "openshell-openclaw", "runs": runs})


def test_no_duplicate_or_private_fields():
    from .live import parse_bundle

    assert parse_bundle('{"kind":"offline"}') == {"kind": "offline"}
    for text in ('{"kind":"offline","kind":"openshell-openclaw"}',
                 '{"runs":[{"turn_token":"hidden"}]}', '{"prompt":"private"}'):
        with pytest.raises(ValueError):
            parse_bundle(text)


@pytest.mark.parametrize("fault", ["host_probe", "other_model", "same_session", "bad_count", "late",
                                     "missing_id", "no_scan", "no_digest", "leak", "bad_id", "different_request",
                                     "no_followup_schema", "no_explain_schema", "changed_followup_schema",
                                     "wrong_explain_schema", "no_followup_request", "no_explain_request"])
def test_recorder_correlation(fault):
    from .live import check_inventory

    schemas = {
        "evidence__get_payout": "payout_id",
        "evidence__get_provider_history": "provider_payment_id",
        "evidence__find_webhook_receipts": "provider_payment_id",
    }
    initial = dict(at="2026-12-17T09:59:58+00:00", initial=True, model="test", digest="a"*64,
                   phase="gather", schemas=schemas, tool_count=3, prompt_sha256="e"*64)
    final = dict(initial, initial=False, at="2026-12-17T10:00:04+00:00", prompt_sha256=None)
    explain = dict(final, phase="explain", initial=True, at="2026-12-17T10:00:05+00:00",
                   schemas={}, tool_count=0)
    initial.update(payout_id="po_1042", initial_leaks=[], request_sha256="e"*64,
                   schemas_sha256="b"*64,
                   analyst_sha256="f"*64)
    final["schemas_sha256"] = "b" * 64
    explain["schemas_sha256"] = EMPTY_TOOLS
    final["request_sha256"] = "d"*64
    explain["request_sha256"] = "c"*64
    entry = dict(case="A", model_digest="a"*64, model="test", result=summary(),
                 capture=[initial, final, explain])
    assert check_inventory(entry) == "f"*64
    if fault == "no_followup_schema":
        del final["schemas_sha256"]
    if fault == "no_explain_schema":
        del explain["schemas_sha256"]
    if fault == "changed_followup_schema":
        final["schemas_sha256"] = "9" * 64
    if fault == "wrong_explain_schema":
        explain["schemas_sha256"] = "b" * 64
    if fault == "no_followup_request":
        del final["request_sha256"]
    if fault == "no_explain_request":
        del explain["request_sha256"]
    if fault == "different_request":
        initial["request_sha256"] = "c" * 64
    if fault == "missing_id":
        del initial["payout_id"]
    if fault == "no_scan":
        del initial["initial_leaks"]
    if fault == "no_digest":
        del initial["prompt_sha256"]
    if fault == "leak":
        initial["initial_leaks"] = ["schema_default"]
    if fault == "bad_id":
        initial["payout_id"] = "po_wrong"
    if fault == "host_probe":
        entry["capture"].insert(1, initial)
    if fault == "other_model":
        final["digest"] = "b"*64
    if fault == "same_session":
        explain["initial"] = False
    if fault == "bad_count":
        explain["tool_count"] = 1
    if fault == "late":
        initial["at"] = "2026-12-17T10:00:02+00:00"
    with pytest.raises(AssertionError):
        check_inventory(entry)


@pytest.mark.parametrize("missing", ["cli", "node", "mcp", "reader_denied", "provider_open", "uid"])
def test_workload_evidence_required(missing):
    from .live import check_containment

    report = dict(cli=True, node=True, mcp=True, reader_denied=True, provider_open=True, uid=1000)
    check_containment(report, 1000)
    report[missing] = False
    with pytest.raises(AssertionError):
        check_containment(report, 1000)


def test_actual_recorder_binds_every_model_visible_field(tmp_path, monkeypatch):
    import runpy

    from types import SimpleNamespace

    from payout_detective.adapters.openclaw import OpenClawRunner

    from .live import check_inventory

    recorder = runpy.run_path(str(Path(__file__).resolve().parents[2] / "runtime/openclaw/record.py"))
    tools = [
        {"type": "function", "function": {
            "name": "evidence__" + name, "description": "Read synthetic data",
            "parameters": {"type": "object", "properties": {arg: {"type": "string"}}, "required": [arg]},
        }}
        for name, arg in (
            ("get_payout", "payout_id"), ("get_provider_history", "provider_payment_id"),
            ("find_webhook_receipts", "provider_payment_id"),
        )
    ]
    observed = []

    def record_prompt(self, session, prompt, *, gather):
        assert gather
        observed.append(prompt)
        return "DONE"

    monkeypatch.setattr(OpenClawRunner, "_turn", record_prompt)
    runner = OpenClawRunner(manifest=tmp_path / "unused.json")
    runner.gather("po_1042", SimpleNamespace(run_id="test"))
    prompt, = observed
    body = {"model": recorder["MODEL"], "messages": [{"role": "user", "content": prompt}],
            "tools": tools}
    row = recorder["inventory"](body)
    expected = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert row["prompt_sha256"] == row["request_sha256"] == expected
    assert row["initial_leaks"] == [] and row["payout_id"] == "po_1042"
    # Correlation only. The synthetic timestamp makes this a verifier unit test.
    row["at"] = "2026-12-17T09:59:59Z"
    entry = dict(case="restricted", capture=[row], model=row["model"], model_digest=row["digest"],
                 result=summary(denied=True))
    assert row["analyst_sha256"] == hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    schema_bytes = json.dumps(tools, sort_keys=True, separators=(",", ":")).encode()
    assert row["schemas_sha256"] == hashlib.sha256(schema_bytes).hexdigest()
    stamped = deepcopy(body)
    stamped["messages"] = [
        {"role": "user", "content": "Current time 2026-12-17 01:42 UTC"},
        {"role": "user", "content": "[Thu 2026-12-17 01:42 UTC] " + prompt},
    ]
    timed = recorder["inventory"](stamped)
    assert timed["analyst_sha256"] == row["analyst_sha256"]
    assert timed["schemas_sha256"] == row["schemas_sha256"]
    assert timed["request_sha256"] != row["request_sha256"]
    stamped["messages"][1]["content"] += " "
    assert recorder["inventory"](stamped)["analyst_sha256"] != row["analyst_sha256"]
    assert check_inventory(entry) == row["analyst_sha256"]
    tools[1]["function"]["description"] = "case B"
    with pytest.raises(ValueError):
        recorder["inventory"](body)
    tools[1]["function"]["description"] = "Read synthetic data"
    tools[0]["function"]["parameters"]["properties"]["payout_id"]["default"] = "pid_hidden"
    with pytest.raises(ValueError):
        recorder["inventory"](body)


@pytest.mark.parametrize("changed", ["A", "F", "B", "restricted", "restored"])
def test_timestamped_envelopes_keep_byte_identical_analyst_request(changed):
    from .live import check_analyst_series

    cases = ["A", "F", "B", "restricted", "restored"]
    prompt = b"Check po_1042"
    digest = hashlib.sha256(prompt).hexdigest()
    entries = []
    for index, case in enumerate(cases):
        request = hashlib.sha256(f"2026-12-17T00:00:0{index}Z".encode() + prompt).hexdigest()
        first = dict(
            at="2026-12-17T09:59:58Z", phase="gather", initial=True,
            analyst_sha256=digest, schemas_sha256="b"*64, prompt_sha256=request, request_sha256=request,
            model="test", digest="a"*64, initial_leaks=[], payout_id="po_1042",
            tool_count=3, schemas={"evidence__get_payout": "payout_id",
                                   "evidence__get_provider_history": "provider_payment_id",
                                   "evidence__find_webhook_receipts": "provider_payment_id"},
        )
        rows = [first]
        if case != "restricted":
            follow = dict(first, initial=False, prompt_sha256=None, at="2026-12-17T10:00:04Z")
            follow.pop("analyst_sha256")
            rows.extend([follow, dict(follow, initial=True, phase="explain", tool_count=0,
                                      schemas={}, schemas_sha256=EMPTY_TOOLS, at="2026-12-17T10:00:05Z")])
        entries.append(dict(case=case, result=summary(case == "restricted"),
                            capture=rows, model="test", model_digest="a"*64))
    check_analyst_series(entries)
    initial = entries[cases.index(changed)]["capture"][0]
    initial["analyst_sha256"] = hashlib.sha256(prompt + b" ").hexdigest()
    with pytest.raises(AssertionError):
        check_analyst_series(entries)
    del initial["analyst_sha256"]
    with pytest.raises(AssertionError):
        check_analyst_series(entries)
    initial["analyst_sha256"] = digest
    initial["request_sha256"] = "0"*64
    with pytest.raises(AssertionError):
        check_analyst_series(entries)

    initial["request_sha256"] = initial["prompt_sha256"]
    initial["schemas_sha256"] = "c"*64
    with pytest.raises(AssertionError):
        check_analyst_series(entries)
    del initial["schemas_sha256"]
    with pytest.raises(AssertionError):
        check_analyst_series(entries)
