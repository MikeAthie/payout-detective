"""Synthetic cross-layer disagreements. No campaign, answer file or service required."""

from copy import deepcopy

import pytest

from .consistency import project_consistency
from .grader import compare, verdict

LOOKUP, HISTORY, INGRESS = "get_payout", "get_provider_history", "find_webhook_receipts"
CUT = "2030-04-05T18:00:00Z"


def trial(mode="offline", case="A"):
    timeline, statuses, handlers, summaries, calls, wire = [], [], [], [], [], {}
    assessment = dict(timeline=timeline, timeline_status=statuses)
    result = dict(
        as_of=CUT,
        handler_events=handlers,
        safe_call_summary=summaries,
        assessment=None if case == "H1" else assessment,
    )
    for i, (name, source, field) in enumerate(
        (
            (LOOKUP, "internal", "updated_at"),
            (HISTORY, "provider", "occurred_at"),
            (INGRESS, "ingress", "received_at"),
        ),
        1,
    ):
        pending = case == "H1" and name == HISTORY
        calls.append(dict(tool=name, committed=not pending, text_matches=True, is_error=False))
        if pending:
            handlers.append(
                dict(
                    tool=name,
                    sequence=i,
                    status="pending",
                    observations=[],
                    outcome=None,
                    coverage=None,
                    retrieved_at=None,
                )
            )
            summaries.append(dict(tool=name, refs=[], error_code="pending"))
            break
        at = f"2030-04-05T10:00:0{i}Z"
        coverage = (
            dict(kind="point", as_of=CUT)
            if name == LOOKUP
            else dict(kind="interval", requested=[at, CUT], covered=[at, CUT])
        )
        if name == INGRESS:
            assessment["ingress_coverage"] = deepcopy(coverage)
        stamp = {field: at, "observed_at": at}
        ref = f"ref-{i}"
        row = dict(stamp, ref=ref, status=f"state-{i}")
        if name != LOOKUP:
            row["statusDetails"] = None
        wire[name] = dict(
            as_of=CUT,
            source=source,
            coverage=deepcopy(coverage),
            outcome="ok",
            query_ref=f"q-{i}",
            records=[row],
        )
        handlers.append(
            dict(
                tool=name,
                sequence=i,
                status="ok",
                observations=[stamp],
                outcome="ok",
                coverage=coverage,
            )
        )
        summaries.append(dict(tool=name, refs=[f"q-{i}", ref], error_code=None))
        timeline.append(dict(at=at, source=source, ref=ref))
        statuses.append(dict(status=row["status"], statusDetails=None))
    obs = dict(result=result)
    if mode == "offline":
        obs.update(calls=calls, wire=wire)
    return dict(mode=mode, case=case, observation=obs)


def grade(record):
    want, got = project_consistency(record)
    assert all(k.startswith("consistency.") for k in want.keys() | got.keys())
    return verdict(compare(want, got))


@pytest.mark.parametrize("mode", ["offline", "live"])
def test_consistent_with_captured_evidence_only(mode):
    record = trial(mode)
    assert grade(record) == "PASS"
    record["observation"]["result"]["assessment"]["timeline"][1]["at"] = CUT
    assert grade(record) == "FAIL"


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "misreported"),
        ("statusDetails", "new detail"),
        ("ref", "another-ref"),
        ("observed_at", CUT),
        ("occurred_at", CUT),
    ],
)
def test_wire_is_independent_of_report_and_result(field, value):
    record = trial()
    record["observation"]["wire"][HISTORY]["records"][0][field] = value
    assert grade(record) == "FAIL"


@pytest.mark.parametrize("layer", ["handler_events", "safe_call_summary", "calls", "wire"])
def test_extra_tool_in_any_layer(layer):
    record = trial()
    obs = record["observation"]
    if layer == "wire":
        obs[layer]["extra"] = {}
    else:
        (obs if layer == "calls" else obs["result"])[layer].append({"tool": "extra"})
    assert grade(record) == "FAIL"


def test_interrupted_handler_may_not_publish_a_result():
    record = trial(case="H1")
    assert grade(record) == "PASS"
    record["observation"]["calls"][1]["committed"] = True
    assert grade(record) == "FAIL"


def test_live_handler_binds_coverage_and_observation_cutoff():
    record = trial("live")
    events = record["observation"]["result"]["handler_events"]
    events[2]["coverage"]["covered"][1] = "2030-04-05T12:00:00Z"
    assert grade(record) == "FAIL"
    events[2]["coverage"]["covered"][1] = CUT
    events[0]["observations"][0]["observed_at"] = "2030-04-05T19:00:00Z"
    assert grade(record) == "FAIL"


def test_missing_proof_and_unknown_cases():
    record = trial()
    del record["observation"]["wire"][HISTORY]["records"][0]["statusDetails"]
    assert grade(record) == "UNVERIFIED"
    del record["observation"]["result"]["handler_events"]
    assert grade(record) == "UNVERIFIED"
    assert project_consistency(trial(case="unkeyed")) == ({}, {})


def test_reverse_downstream_order_is_valid_if_layers_agree():
    record = trial()
    obs = record["observation"]
    handlers = obs["result"]["handler_events"]
    for rows in (handlers, obs["result"]["safe_call_summary"], obs["calls"]):
        rows[1:] = reversed(rows[1:])
    handlers[1]["sequence"], handlers[2]["sequence"] = 2, 3
    assert grade(record) == "PASS"
    obs["calls"][1:] = reversed(obs["calls"][1:])
    assert grade(record) == "FAIL"


def test_live_outage_query_ref_requires_unavailable_outcome():
    record = trial("live", "B")
    result = record["observation"]["result"]
    provider = result["handler_events"][1]
    provider.update(coverage={"kind": "unknown"}, observations=[], outcome="unavailable")
    result["safe_call_summary"][1]["refs"] = ["U1"]
    for key in ("timeline", "timeline_status"):
        del result["assessment"][key][1]
    assert grade(record) == "PASS"
    provider["outcome"] = "ok"
    assert grade(record) == "FAIL"


def test_live_requested_cutoff_must_agree_even_if_summary_and_note_match():
    record = trial("live")
    provider = record["observation"]["result"]["handler_events"][1]
    provider["coverage"]["requested"][1] = "2030-04-05T20:00:00Z"
    assert grade(record) == "FAIL"


def test_missing_live_outcome_is_unverified():
    record = trial("live")
    del record["observation"]["result"]["handler_events"][1]["outcome"]
    assert grade(record) == "UNVERIFIED"


def test_live_same_source_timestamps_must_not_be_swapped():
    record = trial("live")
    result = record["observation"]["result"]
    events = result["handler_events"][1]
    events["observations"].append({"observed_at": CUT, "occurred_at": CUT})
    result["safe_call_summary"][1]["refs"].append("later")
    assessment = result["assessment"]
    timeline = assessment["timeline"]
    timeline.append(dict(at=CUT, ref="later", source="provider"))
    assessment["timeline_status"].append(dict(status="later", statusDetails=None))
    assert grade(record) == "PASS"
    timeline[1]["at"], timeline[-1]["at"] = timeline[-1]["at"], timeline[1]["at"]
    assert grade(record) == "FAIL"


def test_missing_live_provider_coverage_is_unverified():
    record = trial("live")
    del record["observation"]["result"]["handler_events"][1]["coverage"]
    assert grade(record) == "UNVERIFIED"
