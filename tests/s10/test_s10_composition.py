"""Offline composition. Only the two model turns are scripted."""

import errno
import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from payout_detective import cli
from payout_detective.adapters.contracts import parse_json
from payout_detective.adapters.tools import dispatch
from payout_detective.adapters.trace import TraceWriter
from payout_detective.application.ports import TurnError
from payout_detective.domain.model import ExplanationPlan, ReaderManifest, TurnReceipt

ROOT = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture
def scripted(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PAYOUT_DETECTIVE_FIXTURE_ROOT", str(ROOT))
    monkeypatch.setenv("PAYOUT_DETECTIVE_DIAGNOSTICS", "1")
    monkeypatch.setenv("TMPDIR", str(tmp_path))

    def run(revision="A", *, fault=None, payout="po_1042"):
        monkeypatch.setenv("PAYOUT_DETECTIVE_REVISION", revision)
        turns = []
        opens = []
        real_open = Path.open

        def watched(path, *args, **kwargs):
            if path.parent == ROOT / "provider":
                opens.append((path.name, tuple(turns)))
                if fault == "denial":
                    raise PermissionError(errno.EACCES, "PRIVATE_SENTINEL", str(path))
            return real_open(path, *args, **kwargs)

        class Runner:
            def __init__(self, *, manifest):
                self.manifest = parse_json(ReaderManifest, manifest.read_bytes())

            def gather(self, payout_id, session):
                turns.append("gather")
                if fault == "launch":
                    raise TurnError("launch_failed")
                if fault == "timeout":
                    raise TurnError("turn_timeout")
                m = self.manifest
                writer = TraceWriter(m.scope, m.trace_dir)
                first = dispatch(m, writer, "get_payout", {"payout_id": payout_id})
                if first.records:
                    turns.append("mapped")
                    payment = first.records[0].provider_payment_id
                    arguments = {"provider_payment_id": payment}
                    if fault == "unauthorized":
                        arguments = {"provider_payment_id": "pid_PRIVATE_SENTINEL"}
                    try:
                        dispatch(m, writer, "get_provider_history", arguments)
                    except (PermissionError, ValueError):
                        raise TurnError("runtime_failed") from None
                    if fault != "omitted":
                        dispatch(m, writer, "find_webhook_receipts", arguments)
                return TurnReceipt(
                    run_id=session.run_id,
                    process_ok=True,
                    envelope_ok=True,
                    acknowledgment="DONE",
                )

            def explain(self, explanation_input, session):
                turns.append("explain")
                if revision in ("B", "C"):
                    ref = "U1" if revision == "B" else "P2"
                    links = (("recheck_provider", "provider_outcome", (ref,)),)
                elif revision == "E":
                    links = (
                        ("verify_return", "provider_outcome", ("P3",)),
                        ("verify_recredit", "merchant_recredit", ()),
                        ("trace_processing", "return_receipt", ("W2",)),
                    )
                else:
                    links = (
                        ("verify_return", "provider_outcome", ("P3",)),
                        ("verify_recredit", "merchant_recredit", ()),
                        ("compare_delivery", "return_receipt", ("P3", "WQ1")),
                    )
                return ExplanationPlan(
                    turn_token=explanation_input.turn_token,
                    emphasis=(),
                    hypothesis="none",
                    links=links,
                )

        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", watched)
            status = cli.main([payout], runner_factory=Runner)
        out, err = capsys.readouterr()
        assert not list(tmp_path.iterdir())
        assert "PRIVATE_SENTINEL" not in out + err
        assert not any(
            word in out + err for word in ("manifest", "arguments_json", "turn_token", str(ROOT))
        )
        assert opens == (
            []
            if "mapped" not in turns or fault == "unauthorized"
            else [(f"{revision}.json", ("gather", "mapped"))]
        )
        assert err.count("PD_RESULT ") == 1, (status, err)
        data = json.loads(err.splitlines()[-1].removeprefix("PD_RESULT "))
        assert status == data["exit_code"]
        assert ("explain" in turns) == (status == 0)
        return out, data

    return run


@pytest.mark.parametrize("revision", ["A", "F", "B", "C"])
def test_s10_01_02_sealed_handler_projection(scripted, revision):
    out, data = scripted(revision)
    assert data["exit_code"] == 0 and data["explanation_status"] == "accepted"
    calls = data["safe_call_summary"]
    events = data["handler_events"]
    assert len(calls) == len(events) == 3
    assert len({e["child_id"] for e in events}) == 1
    assert re.fullmatch("[a-f0-9]{32}", events[0]["child_id"])
    previous = None
    for sequence, (event, call) in enumerate(zip(events, calls, strict=True), 1):
        assert (event["sequence"], event["tool"], event["status"]) == (sequence, call["tool"], "ok")
        start, end = (datetime.fromisoformat(event[k]) for k in ("started_at", "retrieved_at"))
        assert start <= end and (previous is None or previous <= start)
        previous = end
    assert events[1]["outcome"] == ("unavailable" if revision == "B" else "ok")
    payment = calls[1]["queried_id"]
    assert payment and calls[2]["queried_id"] == payment and out.count(payment) == 2
    assert (payment != "pid_7K2M") == (revision == "F")
    if revision == "C":
        assert "The provider reported that the payout failed. [P2]" in out and "08:45:00 UTC" in out
        assert "Recheck the provider. [P2]" in out and "P3" not in out + json.dumps(data)
    elif revision == "B":
        assert "U1" in out and "P3" not in out and "return" not in out.lower()
    else:
        assert "recorded a return. [P3]" in out and "R03" in out


@pytest.mark.parametrize("fault", ["denial", "omitted", "timeout", "unauthorized"])
def test_s10_04_incomplete_gathering(scripted, fault):
    out, data = scripted(fault=fault)
    assert data["exit_code"] == 3 and data["route"]["rule_id"] == "R02"
    assert data["assessment"] is data["explanation"] is None
    note, _, calls = out.partition("Reader calls")
    assert "manual review" in note and "P3" not in note and "U1" not in out
    assert "Findings" not in note and "Timeline" not in note
    assert "P3" not in calls
    if fault == "omitted":
        assert "get_provider_history pid_7K2M" in calls
        assert data["safe_call_summary"][1]["refs"] == ["PQ1", "P1", "P2", "P3"]
    if fault == "denial":
        assert "EACCES" in out and "EACCES" in data["diagnostics"]
        provider = data["safe_call_summary"][1]
        assert provider["queried_id"] == "pid_7K2M" and not provider["refs"]
        assert data["handler_events"][1]["status"] == "error"
        assert data["handler_events"][1]["outcome"] is None
    elif fault == "timeout":
        assert data["handler_events"] == [] and "turn_timeout" in data["diagnostics"]


def test_s10_05_unresolved_payout(scripted):
    out, data = scripted(payout="po_missing")
    assert data["exit_code"] == 2 and len(data["handler_events"]) == 1
    assert "R01" in out and "Clarify the payout attempt" in out
    assert "pid_" not in out and data["assessment"] is None


def test_s10_03_real_ingress_query_is_not_a_receipt_prefix(scripted, monkeypatch):
    from payout_detective.adapters import receipts

    read = receipts.find_webhook_receipts

    def relabeled(*args, **kwargs):
        result = read(*args, **kwargs)
        earlier, match = result.records
        return result.model_copy(
            update={
                "query_ref": "QUERY_3",
                "records": (earlier.model_copy(update={"ref": "WQ2"}), match),
            }
        )

    monkeypatch.setattr(receipts, "find_webhook_receipts", relabeled)
    out, data = scripted("E")
    assert data["exit_code"] == 0
    assert data["safe_call_summary"][2]["refs"] == ["QUERY_3", "WQ2", "W2"]
    assert "Ingress logged a completion update. [WQ2]" in out
    assert "Trace processing. [W2]" in out
    (search,) = (line for line in out.splitlines() if line.startswith("Receipt log,"))
    assert search.endswith("[QUERY_3]") and "WQ2" not in search


def test_s10_05_prelaunch_failure_has_no_route_or_false_stage(scripted):
    out, data = scripted(fault="launch")
    assert data["exit_code"] == 5
    assert data["gathering"] is data["assessment"] is data["route"] is None
    assert data["handler_events"] == [] and "launch_failed" in data["diagnostics"]
    assert "gathering not started" in out and "No financial verdict." in out
    assert "None" not in out and "R0" not in out
