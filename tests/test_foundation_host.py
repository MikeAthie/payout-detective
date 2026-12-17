"""Shared value objects round-trip independently of S01–S10."""

import pytest
from pydantic import ValidationError


def test_run_context_and_ports(tmp_path):
    from payout_detective.adapters.contracts import demo_scope, parse_json
    from payout_detective.application.ports import AgentRunner, EvidenceTrace, TraceWriter, TurnError
    from payout_detective.domain.model import ReaderManifest, RunRequest, Session, TurnReceipt

    scope = demo_scope("run1")
    assert (scope.attempt_id, scope.rules_version, scope.policy_version) == ("a_1", "1", "1")
    assert "pid_" not in scope.model_dump_json()
    manifest = ReaderManifest(scope=scope, fixture_root=tmp_path, trace_dir=tmp_path / "trace")
    assert parse_json(ReaderManifest, manifest.model_dump_json()) == manifest
    gather = Session(run_id="run1", workspace=tmp_path / "g", config=tmp_path / "gc", deadline=20.0)
    explain = Session(run_id="run1", workspace=tmp_path / "e", config=tmp_path / "ec", deadline=40.0)
    request = RunRequest(scope=scope, gather_session=gather, explain_session=explain)
    assert request.gather_session != request.explain_session
    turn = TurnReceipt(run_id="run1", process_ok=True, envelope_ok=True, acknowledgment="DONE")
    assert turn.shutdown_confirmed and not turn.diagnostics
    error = TurnError("timeout", shutdown_confirmed=False)
    assert error.code == "timeout" and not error.shutdown_confirmed
    assert all(callable(f) for f in (AgentRunner.explain, AgentRunner.gather, EvidenceTrace.seal,
                                     TraceWriter.execute))
    with pytest.raises(ValidationError):
        demo_scope("run", "../A")


def test_trace_and_result_are_immutable():
    from payout_detective.adapters.contracts import demo_scope, parse_json
    from payout_detective.domain.model import (
        CallRecord, Check, GatherResult, InvestigationResult, RoutingDecision, SafeCall,
    )

    scope = demo_scope("run1")
    record = CallRecord(run_id=scope.run_id, scope_id=scope.scope_id,
                        fixture_revision=scope.fixture_revision, call_id="1", sequence=1,
                        tool="get_payout", arguments_json='{"payout_id":"po_1042"}',
                        started_at=scope.as_of, status="pending")
    assert parse_json(CallRecord, record.model_dump_json()) == record
    summary = (SafeCall(tool=record.tool, queried_id=scope.payout_id),)
    gather = GatherResult(gathering="incomplete", safe_call_summary=summary)
    check = Check(id="manual_review", team="Support")
    route = RoutingDecision(policy_version="1", rule_id="R02", disposition="keep_open",
                            primary="Support", supporting=None, checks=(check,))
    result = InvestigationResult(run_id=scope.run_id, scope=scope, gathering=gather.gathering,
                                 assessment=None, route=route, explanation_status="skipped",
                                 safe_call_summary=summary, exit_code=3)
    assert parse_json(InvestigationResult, result.model_dump_json()) == result
    with pytest.raises(ValidationError):
        result.route.checks[0].team = "Other"


def test_strict_plan_separates_candidate_from_accepted_choices():
    from payout_detective.adapters.contracts import demo_scope, parse_json
    from payout_detective.domain.model import (
        AcceptedPlan, Check, ExplanationInput, ExplanationPlan, FinancialAssessment, Finding,
        Rejection, RoutingDecision, TimelineEntry, UnknownCoverage,
    )

    scope = demo_scope("run")
    entry = TimelineEntry(source="provider", ref="P2", at=scope.as_of, status="failed")
    finding = Finding(id="provider_outcome", value="failed", reason_code="failed",
                      rule_id="F03", refs=("P2",))
    assessment = FinancialAssessment(scope=scope, rules_version="1", timeline=(entry,),
                                     findings=(finding,), ingress_coverage=UnknownCoverage(kind="unknown"))
    route = RoutingDecision(policy_version="1", rule_id="R04", disposition="keep_open",
                            primary="Payments Operations", supporting=None,
                            checks=(Check(id="recheck_provider", team="Payments Operations"),))
    inputs = ExplanationInput(turn_token="token", assessment=assessment, route=route,
                              reference_index=("P2",))
    raw = ('{"turn_token":"token","emphasis":[],"hypothesis":"none",'
           '"links":[["recheck_provider","provider_outcome",["P2"]]]}')
    candidate = parse_json(ExplanationPlan, raw)
    assert candidate.turn_token == inputs.turn_token
    accepted = AcceptedPlan(**candidate.model_dump(exclude={"turn_token"}))
    assert accepted.links[0][2] == ("P2",)
    assert "turn_token" not in accepted.model_dump()
    assert Rejection(reason_code="wrong_evidence").reason_code == "wrong_evidence"
    with pytest.raises(ValidationError):
        parse_json(ExplanationPlan, raw.replace('"emphasis"', '"prose":"unsafe","emphasis"'))
