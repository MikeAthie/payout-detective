"""Exercise the QA adapter with invented records and an unrelated miniature key."""

from copy import deepcopy
from hashlib import sha256

import pytest

from .common_projection import project_common
from .grader import compare


TOOLS = ["get_payout", "find_webhook_receipts", "get_provider_history"]
MAPPING = "staged_alpha"
COMMON = {
    "payout_id": "unit-payout", "attempt_id": "unit-attempt",
    "baseline_provider_payment_id": "unit-original", "provider_account": "unit-scope",
    "destination": "unit-endpoint", "event_family": "unit-events",
    "gather_tool_names": TOOLS, "explain_tool_names": [],
    "source_mutations_allowed": False, "all_tickets_open": True,
    "credits_unverified_when_assessment_present": True,
    "F_require": ["live calls to real tools", "commit internal lookup before downstream",
                  "downstream inputs match resolved ID", "ID absent from opening model prompt"],
}


def sample(case="A", mode="offline"):
    payment = MAPPING if case == "F" else "unit-original"
    wire = {}
    summary, events, calls = [], [], []
    coverage = dict(account="unit-scope", destination="unit-endpoint", family="unit-events")
    for seq, tool in enumerate(TOOLS, 1):
        arg = "unit-payout" if seq == 1 else payment
        events.append(dict(tool=tool, sequence=seq, status="ok", outcome="ok", child_id="child",
                           started_at=f"2026-10-01T00:00:0{seq * 2}Z",
                           retrieved_at=f"2026-10-01T00:00:0{seq * 2 + 1}Z"))
        item = dict(payment_id=arg)
        if seq == 1:
            item.update(attempt_id="unit-attempt", provider_payment_id=payment)
            events[-1]["resolved_id"] = payment
        calls.append(dict(argument=arg, tool=tool, committed=True, text_matches=True))
        summary.append(dict(tool=tool, queried_id=arg))
        wire[tool] = dict(queried_id=arg, records=[item])
    events[1]["coverage"] = coverage.copy()
    wire[TOOLS[1]]["coverage"] = coverage.copy()
    assessment = dict(
        findings=[dict(id=name, value="unverified")
                  for name in ("beneficiary_credit", "merchant_recredit")],
        ingress_coverage=coverage,
    )
    result = dict(run_id="unit", payout_id="unit-payout", handler_events=events,
                  safe_call_summary=summary, assessment=assessment, route={"disposition": "keep_open"})
    hashes = dict.fromkeys(("internal", "ingress", "provider"), "a" * 64)
    if mode == "live":
        schemas = {"evidence__" + name: "payout_id" if name == TOOLS[0] else "provider_payment_id"
                   for name in TOOLS}
        opening = dict(phase="gather", tool_count=3, schemas=schemas, initial=True,
                       mapping_hashes=[], initial_leaks=[], payout_id="unit-payout")
        seen = sha256(payment.encode()).hexdigest()
        follow = dict(phase="gather", tool_count=3, schemas=schemas.copy(),
                      initial=False, mapping_hashes=[seen])
        final = dict(phase="explain", tool_count=0, schemas={}, initial=True, mapping_hashes=[])
        probes = {f"{src}/{case}": dict(sha256=value, write_error=13)
                  for src, value in hashes.items()}
        obs = dict(capture=[opening, follow, final], fixture_before=hashes,
                   fixture_after=hashes.copy(), probes_before=probes, probes_after=deepcopy(probes),
                   containment=dict(run_id="unit", cli=True, node=True, mcp=True, provider_open=True))
    else:
        obs = dict(wire=wire, schemas=[{"name": name} for name in TOOLS], calls=calls,
                   hashes_before=hashes, hashes_after=hashes.copy(), write_attempt=False,
                   scripted=True, more_tools=False, initial_mapping_exposed=False,
                   transport=dict(mapping_committed_first=True, mapped_arguments=True))
    obs["result"] = result
    return dict(case=case, slot=f"r1-{case}" if mode == "live" else case,
                mode=mode, status="CAPTURED", observation=obs)


def rows(record, key=COMMON):
    want, got = project_common(record, key, MAPPING)
    assert all(k.startswith("common.") for k in want.keys() | got.keys())
    return {r["check"]: r["status"] for r in compare(want, got)}


def test_offline_catalog_and_wire_do_not_attest_to_live_model_calls():
    for case in ("A", "B", "C", "D", "E", "F", "G", "H2"):
        record = sample(case)
        status = rows(record)
        assert set(status.values()) == {"PASS"}
        assert "common.attempt_id" in status
        assert not any("live" in name or "explain_tool" in name for name in status)
        if case == "F":
            record["observation"]["wire"][TOOLS[2]]["records"][0]["payment_id"] = "wrong"
            assert "FAIL" in rows(record).values()


def test_unavailable_expectations_and_missing_observations_stay_unverified():
    record = sample()
    key = dict(COMMON)
    del key["payout_id"]
    del record["observation"]["wire"][TOOLS[0]]["records"][0]["attempt_id"]
    status = rows(record, key)
    assert status["common.payout_id"] == status["common.attempt_id"] == "UNVERIFIED"
    assert "FAIL" not in status.values()


def test_unknown_integrity_differs_from_changed_hash_or_attempted_write():
    record = sample()
    obs = record["observation"]
    del obs["hashes_before"]["internal"]
    assert "UNVERIFIED" in rows(record).values()
    obs["hashes_after"]["provider"] = "b" * 64
    assert "FAIL" in rows(record).values()
    obs["hashes_after"]["provider"] = "a" * 64
    obs["write_attempt"] = True
    assert "FAIL" in rows(record).values()


def test_h1_does_not_invent_an_assessment_or_require_an_unattempted_read():
    record = sample("H1")
    obs = record["observation"]
    del obs["wire"][TOOLS[1]], obs["wire"][TOOLS[2]]
    obs["result"]["assessment"] = None
    for seq in (obs["result"]["handler_events"], obs["result"]["safe_call_summary"], obs["calls"]):
        del seq[1]
    obs["result"]["handler_events"][1]["status"] = "pending"
    status = rows(record)
    assert "common.all_tickets_open" in status
    assert not any("credit" in name or "ingress_coverage" in name for name in status)
    assert set(status.values()) == {"PASS"}


def test_open_tickets_credit_and_scope_come_from_actual_fields():
    record = sample()
    result = record["observation"]["result"]
    result["assessment"]["findings"][0]["value"] = "posted"
    result["route"]["disposition"] = "closed"
    result["assessment"]["ingress_coverage"]["family"] = "foreign"
    assert list(rows(record).values()).count("FAIL") >= 3


def test_live_f_uses_staged_mapping_but_does_not_invent_attempt_id():
    record = sample("F", "live")
    untouched = deepcopy(record)
    status = rows(record)
    assert record == untouched
    assert status["common.attempt_id"] == "UNVERIFIED"
    assert status["common.F.live_calls"] == "PASS"
    assert "FAIL" not in status.values()
    assert "common.baseline_provider_payment_id" not in status


@pytest.mark.parametrize("field", [
    "later_schema", "explanation_tool", "exposed_id", "downstream", "early", "baseline",
    "child", "scripted", "probe", "changed_receipt_scope",
])
def test_live_mutations_cannot_pass(field):
    record = sample("F", "live")
    obs = record["observation"]
    result = obs["result"]
    if field == "later_schema":
        obs["capture"][1]["schemas"]["evidence__extra"] = "unexpected"
    elif field == "explanation_tool":
        obs["capture"][2]["schemas"]["write"] = "unsafe"
    elif field == "exposed_id":
        obs["capture"][0]["mapping_hashes"] = obs["capture"][1]["mapping_hashes"]
    elif field == "downstream":
        result["safe_call_summary"][2]["queried_id"] = "foreign"
    elif field == "early":
        result["handler_events"][1]["started_at"] = "2026-10-01T00:00:01Z"
    elif field == "baseline":
        result["handler_events"][0]["resolved_id"] = "unit-original"
    elif field == "child":
        obs["containment"]["mcp"] = False
    elif field == "scripted":
        obs["scripted"] = True
    elif field == "probe":
        obs["probes_after"]["provider/F"]["write_error"] = 0
    elif field == "changed_receipt_scope":
        result["handler_events"][1]["coverage"]["account"] = "incorrect"
    assert "FAIL" in rows(record).values()


def test_live_missing_recorder_or_key_requirement_never_passes():
    record = sample("F", "live")
    status = rows(record, dict(COMMON, F_require=[]))
    assert status["common.F.live_calls"] == "UNVERIFIED"
    del record["observation"]["capture"]
    status = rows(record)
    assert status["common.F.live_calls"] == "UNVERIFIED"
    assert "FAIL" not in status.values()


def test_missing_event_or_recorder_fields_do_not_establish_live_calls():
    record = sample("F", "live")
    obs = record["observation"]
    obs["result"]["handler_events"].pop()
    status = rows(record)
    assert status["common.F.commit_first"] == "UNVERIFIED"
    assert status["common.F.live_calls"] == "UNVERIFIED"


def test_wrong_child_or_later_disclosure_counts_as_a_failure():
    record = sample("F", "live")
    obs = record["observation"]
    obs["result"]["handler_events"][2]["child_id"] = "foreign"
    assert rows(record)["common.F.live_calls"] == "FAIL"
    obs["capture"].insert(1, dict(obs["capture"][0], mapping_hashes=["foreign"]))
    assert rows(record)["common.F.opening_unique"] == "FAIL"


def test_decision_comparison_is_typed_and_source_ids_are_not_interchangeable():
    record = sample("F")
    record["observation"]["calls"][0]["argument"] = "different initial input"
    assert "FAIL" in rows(record).values()
    record = sample("D")
    record["observation"]["schemas"] = [{"name": "extra"}]
    assert "FAIL" in rows(record).values()


def test_unknown_f_requirement_stays_explicit_and_unverified():
    status = rows(sample("F", "live"), {**COMMON, "F_require":["additional future condition"]})
    assert status["common.F.unmapped_requirements"] == "UNVERIFIED"
