"""Offline integration using the registry, private trace and real S03–S09 services."""

import errno
import json
from pathlib import Path
from time import monotonic
from unittest.mock import Mock
from uuid import uuid4

import pytest

from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.tools import dispatch
from payout_detective.adapters.trace import FileEvidenceTrace, TraceWriter
from payout_detective.application.ports import TurnError
from payout_detective.application.run import InvestigatePayout
from payout_detective.domain.model import (
    ExplanationPlan,
    ReaderManifest,
    RunRequest,
    Session,
    TurnReceipt,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
PROVIDER = "get_provider_history"
INGRESS = "find_webhook_receipts"


class ScriptedTurns:
    """Script only the runner. Discover the downstream argument from the first result."""

    def __init__(self, manifest, fault):
        self.manifest = manifest
        self.fault = fault
        self.sessions = []
        self.inputs = []

    def gather(self, payout_id, session):
        self.sessions.append(session)
        writer = TraceWriter(self.manifest.scope, self.manifest.trace_dir)
        first = dispatch(self.manifest, writer, "get_payout", {"payout_id": payout_id})
        if first.outcome == "ok":
            args = {"provider_payment_id": first.records[0].provider_payment_id}
            for tool in (PROVIDER, INGRESS):
                if self.fault == tool:
                    continue
                try:
                    dispatch(self.manifest, writer, tool, args)
                except PermissionError as exc:
                    raise TurnError("reader_interrupted") from exc
        if self.fault == "after_reads":
            raise TurnError("gather_timeout")
        return TurnReceipt(
            run_id=session.run_id,
            process_ok=True,
            envelope_ok=True,
            acknowledgment="unsafe_text" if self.fault == "ack" else "DONE",
        )

    def explain(self, inputs, session):
        self.sessions.append(session)
        self.inputs.append(inputs)
        if self.fault == "explain":
            raise TurnError("explain_timeout")
        links = (
            ("verify_return", "provider_outcome", ("P3",)),
            ("verify_recredit", "merchant_recredit", ()),
            ("compare_delivery", "return_receipt", ("P3", "WQ1")),
        )
        if self.manifest.scope.fixture_revision == "B":
            links = (("recheck_provider", "provider_outcome", ("U1",)),)
        if self.fault == "plan":
            links = (("verify_return", "provider_outcome", ("unsafe_text",)), *links[1:])
        return ExplanationPlan(
            turn_token=inputs.turn_token,
            emphasis=(),
            hypothesis="none",
            links=links,
        )


def investigate(tmp_path, revision="A", *, fault=None, root=FIXTURES, cleanup=None):
    scope = demo_scope(uuid4().hex, revision)
    private = tmp_path / scope.run_id
    trace_dir = private / "trace"
    trace_dir.mkdir(parents=True)

    def session(phase, budget):
        directory = private / phase
        directory.mkdir()
        return Session(
            workspace=directory,
            config=private / f"{phase}.json",
            deadline=monotonic() + budget,
            run_id=scope.run_id,
        )

    request = RunRequest(
        scope=scope,
        gather_session=session("gather", 60),
        explain_session=session("explain", 120),
    )
    manifest = ReaderManifest(scope=scope, trace_dir=trace_dir, fixture_root=root)
    runner = ScriptedTurns(manifest, fault)
    trace = FileEvidenceTrace(scope, trace_dir)
    result = InvestigatePayout(runner, trace, cleanup=cleanup).run(request)
    return result, runner, trace.seal(scope.run_id)  # cached snapshot from S06


def test_s01_01_05_baseline_then_outage_use_distinct_evidence(tmp_path):
    a, first, a_calls = investigate(tmp_path)
    b, second, b_calls = investigate(tmp_path, "B")
    assert (a.exit_code, b.exit_code) == (0, 0)
    assert a.run_id != b.run_id
    assert first.manifest.trace_dir != second.manifest.trace_dir
    assert {c.run_id for c in a_calls} == {a.run_id}
    assert {c.run_id for c in b_calls} == {b.run_id}
    assert len({s.workspace for s in first.sessions + second.sessions}) == 4
    assert len({s.config for s in first.sessions + second.sessions}) == 4
    assert first.inputs[0].turn_token != second.inputs[0].turn_token
    for result, calls in ((a, a_calls), (b, b_calls)):
        assert result.explanation_status == "accepted"
        assert [c.tool for c in calls] == ["get_payout", PROVIDER, INGRESS]
        assert len(result.safe_call_summary) == 3
    assert a.route.rule_id == "R03" and b.route.rule_id == "R04"
    assert "P3" in first.inputs[0].reference_index
    assert b_calls[1].result.outcome == "unavailable" and b_calls[1].result.records == ()
    assert b.safe_call_summary[1].refs == ("U1",)
    assert set(second.inputs[0].reference_index) == {"LQ1", "L1", "U1", "WQ1", "W1"}
    assert not any(row.source == "provider" for row in b.assessment.timeline)
    assert "P3" not in b.model_dump_json()


def test_s01_02_competing_mappings_leave_only_the_internal_call(tmp_path):
    root = tmp_path / "two-mappings"
    for source in ("internal", "provider", "ingress"):
        (root / source).mkdir(parents=True)
    data = json.loads((FIXTURES / "internal" / "A.json").read_bytes())
    other = dict(data["records"][0], ref="L2", attempt_id="a_2", provider_payment_id="pid_other")
    data["records"].append(other)
    (root / "internal" / "A.json").write_text(json.dumps(data), encoding="utf-8")

    result, runner, calls = investigate(tmp_path, root=root)
    assert [c.tool for c in calls] == ["get_payout"]
    assert calls[0].result.outcome == "ambiguous" and calls[0].result.records == ()
    assert (result.gathering, result.route.rule_id, result.exit_code) == (
        "identity_unresolved",
        "R01",
        2,
    )
    assert result.assessment is None and result.explanation_status == "skipped"
    assert "pid_other" not in result.model_dump_json()
    assert len(runner.sessions) == 1


@pytest.mark.parametrize("fault", [INGRESS, PROVIDER, "after_reads", "ack"])
def test_s01_03_05_no_verdict_or_repair_after_bad_gather(tmp_path, fault):
    result, runner, calls = investigate(tmp_path, fault=fault)
    assert [c.tool for c in calls] == [t for t in ("get_payout", PROVIDER, INGRESS) if t != fault]
    assert result.gathering == ("invalid" if fault == "ack" else "incomplete")
    assert result.exit_code == 3 and result.route.rule_id == "R02"
    assert result.assessment is None and result.explanation_status == "skipped"
    assert len(runner.sessions) == 1 and "unsafe_text" not in result.model_dump_json()


def test_s01_03_denied_provider_open_is_a_failed_read(tmp_path, monkeypatch):
    original_open = Path.open
    denied = FIXTURES / "provider" / "A.json"

    def deny_provider(path, *args, **kwargs):
        if path == denied:
            raise PermissionError(errno.EACCES, "private_path")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_provider)
    result, runner, calls = investigate(tmp_path)
    assert [c.tool for c in calls] == ["get_payout", PROVIDER]
    assert calls[1].status == "error" and calls[1].result is None
    assert result.safe_call_summary[1].error_code == "EACCES"
    assert "EACCES" in result.diagnostics
    assert (result.gathering, result.route.rule_id, result.exit_code) == ("incomplete", "R02", 3)
    assert result.assessment is None and not runner.inputs
    assert "U1" not in result.model_dump_json() and "private_path" not in result.model_dump_json()


@pytest.mark.parametrize(
    "fault, cleanup_fails, status, diagnostic, code",
    [
        ("explain", False, "failed", "explain_timeout", 4),
        ("plan", False, "rejected", "wrong_evidence", 4),
        ("plan", True, "rejected", "wrong_evidence", 5),
    ],
)
def test_s01_03_04_frozen_handoff_survives_explanation_failure(
    tmp_path,
    fault,
    cleanup_fails,
    status,
    diagnostic,
    code,
):
    cleanup = Mock(side_effect=OSError("private_path") if cleanup_fails else None)
    result, runner, _ = investigate(tmp_path, fault=fault, cleanup=cleanup)
    assert (result.exit_code, result.explanation_status) == (code, status)
    assert diagnostic in result.diagnostics and result.explanation is None
    assert result.assessment is runner.inputs[0].assessment
    assert result.route is runner.inputs[0].route
    assert result.route.rule_id == "R03" and len(runner.sessions) == 2
    assert "unsafe_text" not in result.model_dump_json()
    cleanup.assert_called_once_with()


def test_s01_05_observe_one_call_per_service_in_default_wiring(tmp_path, monkeypatch):
    from payout_detective.application import admission, plan
    from payout_detective.domain import financial, routing

    observed = []
    for module, name in (
        (admission, "admit"),
        (financial, "evaluate"),
        (routing, "route"),
        (plan, "validate_plan"),
    ):
        observer = Mock(wraps=getattr(module, name))
        monkeypatch.setattr(module, name, observer)
        observed.append(observer)

    result, runner, _ = investigate(tmp_path, fault="plan")
    assert result.exit_code == 4 and result.explanation_status == "rejected"
    assert len(runner.sessions) == 2
    assert [observer.call_count for observer in observed] == [1, 1, 1, 1]


@pytest.mark.parametrize("turn", ["gather", "explain"])
@pytest.mark.parametrize("failure", [KeyboardInterrupt, ValueError])
@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_s01_03_runner_boundary_interrupt_after_e_reads(
    tmp_path,
    monkeypatch,
    turn,
    failure,
    cleanup_fails,
):
    original = getattr(ScriptedTurns, turn)

    def interrupt(runner, *args):
        original(runner, *args)
        raise failure("unsafe_runner_output")

    monkeypatch.setattr(ScriptedTurns, turn, interrupt)
    cleanup = Mock(side_effect=OSError("private_path") if cleanup_fails else None)
    try:
        result, runner, calls = investigate(tmp_path, "E", cleanup=cleanup)
    except KeyboardInterrupt:
        pytest.fail("runner interrupt escaped the coordinator")

    cleanup.assert_called_once_with()
    assert [c.tool for c in calls] == ["get_payout", PROVIDER, INGRESS]
    assert len(result.safe_call_summary) == 3
    assert "runtime_failed" in result.diagnostics
    assert ("cleanup_failed" in result.diagnostics) == cleanup_fails
    assert "unsafe_runner_output" not in result.model_dump_json()
    assert "private_path" not in result.model_dump_json()
    assert result.explanation is None
    if turn == "gather":
        assert result.exit_code == (5 if cleanup_fails else 3)
        assert (result.gathering, result.route.rule_id) == ("incomplete", "R02")
        assert result.explanation_status == "skipped"
        assert result.assessment is None and not runner.inputs
    else:
        assert result.exit_code == (5 if cleanup_fails else 4)
        assert (result.gathering, result.route.rule_id) == ("complete", "R03")
        assert result.explanation_status == "failed"
        assert result.assessment is runner.inputs[0].assessment
        assert result.route is runner.inputs[0].route
        assert result.route.checks[-1].id == "trace_processing"
        assert any(row.ref == "W2" for row in result.assessment.timeline)


@pytest.mark.parametrize("code", ["setup_failed", "launch_failed"])
def test_s01_03_s02_startup_codes_through_cli(tmp_path, monkeypatch, capsys, code):
    """Exercise S02's real startup checks without starting OpenClaw or making a request."""
    from payout_detective import cli
    from payout_detective.adapters import openclaw

    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("PAYOUT_DETECTIVE_DIAGNOSTICS", "1")
    monkeypatch.setenv("PAYOUT_DETECTIVE_FIXTURE_ROOT", str(FIXTURES))
    monkeypatch.setenv("PAYOUT_DETECTIVE_REVISION", "A")
    launch = Mock(side_effect=FileNotFoundError("private_path"))
    monkeypatch.setattr(openclaw.subprocess, "Popen", launch)

    def factory(*, manifest):
        options = {"endpoint": "invalid"} if code == "setup_failed" else {}
        return openclaw.OpenClawRunner(manifest=manifest, **options)

    assert cli.main(["po_1042"], runner_factory=factory) == 5
    out, err = capsys.readouterr()
    data = json.loads(err.split("PD_RESULT ")[1])
    assert data["diagnostics"] == [code]
    assert data["gathering"] is data["assessment"] is data["route"] is None
    assert data["safe_call_summary"] == data["handler_events"] == []
    assert "private_path" not in out + err
    assert launch.call_count == (code == "launch_failed")
    assert not list(tmp_path.iterdir())
