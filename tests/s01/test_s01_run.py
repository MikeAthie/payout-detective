"""Lifecycle boundaries with scripted turns and no fixture or model access."""

from time import monotonic
from unittest.mock import Mock, call

import pytest

from payout_detective.adapters.contracts import demo_scope
from payout_detective.application.ports import TurnError
from payout_detective.application.run import InvestigatePayout
from payout_detective.domain import model as m


def request_for(root, revision="A"):
    scope = demo_scope(f"run_{revision}", revision)

    def session(phase, budget):
        workspace = root / scope.run_id / phase
        workspace.mkdir(parents=True)
        return m.Session(
            workspace=workspace,
            config=workspace.with_suffix(".json"),
            deadline=monotonic() + budget,
            run_id=scope.run_id,
        )

    return m.RunRequest(
        scope=scope,
        gather_session=session("gather", 60),
        explain_session=session("explain", 120),
    )


def decision(rule, check, team="Support"):
    return m.RoutingDecision(
        policy_version="1",
        rule_id=rule,
        disposition="keep_open",
        primary=team,
        supporting=None,
        checks=(m.Check(id=check, team=team),),
    )


def scripted(request):
    """Double the services separately so we can check call order and identity."""
    scope = request.scope
    io = Mock()
    io.runner.gather.return_value = m.TurnReceipt(
        run_id=scope.run_id,
        process_ok=True,
        envelope_ok=True,
        acknowledgment="DONE",
    )
    io.trace.seal.return_value = (object(), object(), object())
    evidence = Mock(scope=scope)
    evidence.internal.query_ref = "LQ1"
    evidence.internal.records = (Mock(ref="L1"),)
    evidence.ingress.query_ref = "WQ1"
    evidence.ingress.records = (Mock(ref="W1"),)
    outage = scope.fixture_revision == "B"
    evidence.provider.query_ref = "U1" if outage else "PQ1"
    evidence.provider.records = () if outage else tuple(Mock(ref=f"P{i}") for i in (1, 2, 3))
    io.admit.return_value = Mock(
        gathering="complete",
        evidence=evidence,
        diagnostics=(),
        safe_call_summary=(),
    )
    ref = "U1" if outage else "P3"
    io.evaluate.return_value = m.FinancialAssessment(
        scope=scope,
        rules_version="1",
        timeline=(),
        findings=(
            m.Finding(
                id="provider_outcome",
                value="unverified" if outage else "returned",
                reason_code="unavailable" if outage else "payment_returned",
                rule_id="F05" if outage else "F04",
                refs=(ref,),
            ),
        ),
        ingress_coverage=m.UnknownCoverage(kind="unknown"),
    )
    check = "recheck_provider" if outage else "verify_return"
    io.route.return_value = decision("R04" if outage else "R03", check, "Payments Operations")
    choices = dict(emphasis=(), hypothesis="none", links=((check, "provider_outcome", (ref,)),))
    io.runner.explain.side_effect = lambda inp, session: m.ExplanationPlan(
        turn_token=inp.turn_token,
        **choices,
    )
    io.validate_plan.return_value = m.AcceptedPlan(**choices)
    return io


def run(io, request):
    return InvestigatePayout(
        io.runner,
        io.trace,
        cleanup=io.cleanup,
        admit=io.admit,
        evaluate=io.evaluate,
        route=io.route,
        validate_plan=io.validate_plan,
    ).run(request)


def test_s01_01_consecutive_runs_have_private_references_and_tokens(tmp_path):
    a, b = (request_for(tmp_path, rev) for rev in ("A", "B"))
    first, second = scripted(a), scripted(b)
    result_a = run(first, a)
    result_b = run(second, b)

    assert result_a.exit_code == result_b.exit_code == 0
    assert result_a.run_id != result_b.run_id
    first.trace.seal.assert_called_once_with(a.scope.run_id)
    second.trace.seal.assert_called_once_with(b.scope.run_id)
    assert (
        len({s.workspace for req in (a, b) for s in (req.gather_session, req.explain_session)}) == 4
    )
    input_a = first.runner.explain.call_args.args[0]
    input_b = second.runner.explain.call_args.args[0]
    assert input_a.turn_token != input_b.turn_token
    assert set(input_a.reference_index) == {"LQ1", "L1", "PQ1", "P1", "P2", "P3", "WQ1", "W1"}
    assert set(input_b.reference_index) == {"LQ1", "L1", "U1", "WQ1", "W1"}
    assert result_a.route.rule_id == "R03"
    assert result_b.route.rule_id == "R04"
    assert "P3" not in result_b.model_dump_json()


def test_s01_05_exactly_two_turns_and_one_decision_pair(tmp_path):
    req = request_for(tmp_path)
    io = scripted(req)
    result = run(io, req)

    assert (result.gathering, result.explanation_status, result.exit_code) == (
        "complete",
        "accepted",
        0,
    )
    assert [c[0] for c in io.mock_calls] == [
        "runner.gather",
        "trace.seal",
        "admit",
        "evaluate",
        "route",
        "runner.explain",
        "validate_plan",
        "cleanup",
    ]
    io.runner.gather.assert_called_once_with("po_1042", req.gather_session)
    io.admit.assert_called_once_with(
        req.scope, io.trace.seal.return_value, io.runner.gather.return_value
    )
    io.evaluate.assert_called_once_with(io.admit.return_value.evidence, "1")
    io.route.assert_called_once_with("complete", io.evaluate.return_value, "1")
    inp, session = io.runner.explain.call_args.args
    assert session == req.explain_session
    assert inp.assessment is result.assessment is io.evaluate.return_value
    assert inp.route is result.route is io.route.return_value
    assert io.validate_plan.call_args.args[1] is inp
    assert result.explanation is io.validate_plan.return_value
    with pytest.raises(ValueError):
        result.route.rule_id = "R01"
    with pytest.raises(ValueError):
        result.assessment.findings[0].value = "paid"


@pytest.mark.parametrize(
    "reason, gathering, route, check, exit_code",
    [
        ("ambiguous", "identity_unresolved", "R01", "clarify_attempt", 2),
        ("not_found", "identity_unresolved", "R01", "clarify_attempt", 2),
        ("missing_ingress", "incomplete", "R02", "manual_review", 3),
        ("missing_provider", "incomplete", "R02", "manual_review", 3),
        ("wrong_scope", "invalid", "R02", "manual_review", 3),
    ],
)
def test_s01_02_05_stop_without_supplementing_reads(
    tmp_path, reason, gathering, route, check, exit_code
):
    req = request_for(tmp_path)
    io = scripted(req)
    calls = [m.SafeCall(tool="get_payout", queried_id="po_1042")]
    if reason.startswith("missing_"):
        tool = "get_provider_history" if reason == "missing_ingress" else "find_webhook_receipts"
        calls.append(m.SafeCall(tool=tool, queried_id="pid_7K2M"))
    io.trace.seal.return_value = tuple(object() for _ in calls)
    io.admit.return_value = m.GatherResult(
        gathering=gathering,
        safe_call_summary=tuple(calls),
        diagnostics=(reason,),
    )
    io.route.return_value = decision(route, check)
    result = run(io, req)

    assert result.exit_code == exit_code
    assert result.gathering == gathering
    assert result.assessment is result.explanation is None
    assert result.explanation_status == "skipped"
    assert result.route.rule_id == route
    assert result.safe_call_summary == tuple(calls)
    assert result.diagnostics == (reason,)
    assert [c[0] for c in io.mock_calls] == [
        "runner.gather",
        "trace.seal",
        "admit",
        "route",
        "cleanup",
    ]
    io.route.assert_called_once_with(gathering, None, "1")


def test_s01_03_interrupted_gather_still_admits_after_shutdown(tmp_path):
    req = request_for(tmp_path)
    io = scripted(req)
    io.runner.gather.side_effect = TurnError("gather_timeout")
    denied = m.SafeCall(tool="get_provider_history", queried_id="pid_7K2M", error_code="EACCES")
    io.admit.return_value = m.GatherResult(
        gathering="incomplete",
        diagnostics=("EACCES",),
        safe_call_summary=(denied,),
    )
    io.route.return_value = decision("R02", "manual_review")
    result = run(io, req)

    assert [c[0] for c in io.mock_calls] == [
        "runner.gather",
        "trace.seal",
        "admit",
        "route",
        "cleanup",
    ]
    scope, calls, receipt = io.admit.call_args.args
    assert scope == req.scope and calls is io.trace.seal.return_value
    assert receipt.run_id == scope.run_id and receipt.shutdown_confirmed
    assert not receipt.process_ok and receipt.acknowledgment is None
    assert (result.gathering, result.route.rule_id, result.exit_code) == ("incomplete", "R02", 3)
    assert result.explanation_status == "skipped" and result.assessment is None
    assert result.safe_call_summary == (denied,)
    assert set(result.diagnostics) == {"gather_timeout", "EACCES"}


@pytest.mark.parametrize("failure", ["receipt", "exception"])
def test_s01_03_unconfirmed_gather_shutdown_never_seals(tmp_path, failure):
    req = request_for(tmp_path)
    io = scripted(req)
    if failure == "receipt":
        io.runner.gather.return_value = io.runner.gather.return_value.model_copy(
            update={"shutdown_confirmed": False},
        )
    else:
        io.runner.gather.side_effect = TurnError("gather_timeout", shutdown_confirmed=False)
    io.route.return_value = decision("R02", "manual_review")
    result = run(io, req)

    assert result.exit_code == 5
    assert "shutdown_unconfirmed" in result.diagnostics
    assert result.assessment is None
    io.trace.seal.assert_not_called()
    io.admit.assert_not_called()
    io.evaluate.assert_not_called()
    io.runner.explain.assert_not_called()
    io.cleanup.assert_called_once_with()


@pytest.mark.parametrize("confirmed, expected", [(True, 4), (False, 5)])
def test_s01_03_interrupted_explanation_keeps_both_decisions(tmp_path, confirmed, expected):
    req = request_for(tmp_path)
    io = scripted(req)
    io.runner.explain.side_effect = TurnError("explain_timeout", shutdown_confirmed=confirmed)
    result = run(io, req)

    assert (result.gathering, result.explanation_status, result.exit_code) == (
        "complete",
        "failed",
        expected,
    )
    assert "explain_timeout" in result.diagnostics
    assert ("shutdown_unconfirmed" in result.diagnostics) is not confirmed
    assert result.assessment is io.evaluate.return_value
    assert result.route is io.route.return_value
    assert result.explanation is None
    io.validate_plan.assert_not_called()
    io.evaluate.assert_called_once()
    io.route.assert_called_once()
    io.cleanup.assert_called_once_with()


def test_s01_03_corrupt_trace_fails_closed(tmp_path):
    req = request_for(tmp_path)
    io = scripted(req)
    io.trace.seal.side_effect = ValueError("untrusted filename")
    io.route.return_value = decision("R02", "manual_review")
    result = run(io, req)

    assert (result.gathering, result.route.rule_id, result.exit_code) == ("invalid", "R02", 3)
    assert result.assessment is None
    assert "untrusted filename" not in result.model_dump_json()
    io.admit.assert_not_called()
    io.runner.explain.assert_not_called()
    io.cleanup.assert_called_once_with()


@pytest.mark.parametrize("rejected_by", ["decoder", "validator"])
@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_s01_04_05_rejection_is_final_and_cleanup_has_priority(
    tmp_path, rejected_by, cleanup_fails
):
    req = request_for(tmp_path)
    io = scripted(req)
    rejection = m.Rejection(reason_code="wrong_evidence")
    if rejected_by == "decoder":
        io.runner.explain.side_effect = None
        io.runner.explain.return_value = rejection
    else:
        io.runner.explain.side_effect = lambda inp, session: m.ExplanationPlan(
            turn_token=inp.turn_token,
            emphasis=(),
            hypothesis="unsafe_model_claim",
            links=(),
        )
        io.validate_plan.return_value = rejection
    if cleanup_fails:
        io.cleanup.side_effect = OSError("private_path")
    result = run(io, req)

    assert result.exit_code == (5 if cleanup_fails else 4)
    assert result.explanation_status == "rejected" and result.explanation is None
    assert "wrong_evidence" in result.diagnostics
    assert ("cleanup_failed" in result.diagnostics) == cleanup_fails
    assert result.assessment is io.evaluate.return_value
    assert result.route is io.route.return_value
    assert "unsafe_model_claim" not in result.model_dump_json()
    assert "private_path" not in result.model_dump_json()
    assert io.validate_plan.call_count == (rejected_by == "validator")
    io.runner.gather.assert_called_once()
    io.runner.explain.assert_called_once()
    io.evaluate.assert_called_once()
    io.route.assert_called_once()
    io.cleanup.assert_called_once_with()


@pytest.mark.parametrize(
    "bad_field",
    ["rules_version", "policy_version", "run_id", "workspace", "nested", "config", "deadline"],
)
def test_s01_setup_rejects_invalid_context_before_launch(tmp_path, bad_field):
    req = request_for(tmp_path)
    io = scripted(req)
    if bad_field.endswith("_version"):
        scope = req.scope.model_copy(update={bad_field: "unknown"})
        req = req.model_copy(update={"scope": scope})
    else:
        gather = req.gather_session
        edits = {
            "run_id": {"run_id": "stale_run"},
            "workspace": {"workspace": gather.workspace},
            "nested": {"workspace": gather.workspace / "nested"},
            "config": {"config": gather.config},
            "deadline": {"deadline": -1.0},
        }
        explain = req.explain_session.model_copy(update=edits[bad_field])
        req = req.model_copy(update={"explain_session": explain})
    result = run(io, req)

    assert result.exit_code == 5 and result.diagnostics
    assert result.gathering is result.route is result.assessment is None
    assert result.explanation_status == "skipped"
    assert io.mock_calls == [call.cleanup()]


@pytest.mark.parametrize("stage", ["admit", "evaluate", "route", "validate_plan"])
def test_s01_invariant_error_preserves_only_completed_stages(tmp_path, stage):
    req = request_for(tmp_path)
    io = scripted(req)
    getattr(io, stage).side_effect = ValueError("sensitive details")
    result = run(io, req)

    assert result.exit_code == 5 and result.diagnostics
    assert "sensitive details" not in result.model_dump_json()
    assert result.gathering == (None if stage == "admit" else "complete")
    assert result.assessment is (
        io.evaluate.return_value if stage in ("route", "validate_plan") else None
    )
    assert result.route is (io.route.return_value if stage == "validate_plan" else None)
    assert result.explanation is None
    assert result.explanation_status == ("failed" if stage == "validate_plan" else "skipped")
    assert io.runner.explain.call_count == (stage == "validate_plan")
    io.cleanup.assert_called_once_with()


@pytest.mark.parametrize(
    "fault", ["missing_evidence", "wrong_scope", "wrong_rules", "wrong_policy", "stop_route"]
)
def test_s01_prevents_inconsistent_stage_outputs_reaching_next_turn(tmp_path, fault):
    req = request_for(tmp_path)
    io = scripted(req)
    assessment = io.evaluate.return_value
    route = io.route.return_value
    if fault == "missing_evidence":
        io.admit.return_value = m.GatherResult(gathering="complete")
    elif fault == "wrong_scope":
        io.admit.return_value.evidence.scope = demo_scope("other")
    elif fault == "wrong_rules":
        io.evaluate.return_value = assessment.model_copy(update={"rules_version": "other"})
    elif fault == "wrong_policy":
        io.route.return_value = route.model_copy(update={"policy_version": "other"})
    else:
        io.route.return_value = decision("R01", "clarify_attempt")
    result = run(io, req)

    assert result.exit_code == 5
    assert result.route is None and result.explanation is None
    if fault in ("missing_evidence", "wrong_scope"):
        io.evaluate.assert_not_called()
    if fault in ("missing_evidence", "wrong_scope", "wrong_rules"):
        io.route.assert_not_called()
        assert result.assessment is None
    io.runner.explain.assert_not_called()
    io.cleanup.assert_called_once_with()


def test_s01_05_misbound_stop_route_is_never_returned(tmp_path):
    req = request_for(tmp_path)
    io = scripted(req)
    io.admit.return_value = m.GatherResult(gathering="incomplete")
    io.route.return_value = decision("R01", "clarify_attempt")
    result = run(io, req)

    assert (result.exit_code, result.route, result.assessment) == (5, None, None)
    io.runner.explain.assert_not_called()


def test_s01_05_cannot_certify_a_failed_process_even_if_admission_disagrees(tmp_path):
    req = request_for(tmp_path)
    io = scripted(req)
    io.runner.gather.return_value = io.runner.gather.return_value.model_copy(
        update={"process_ok": False},
    )
    result = run(io, req)

    io.trace.seal.assert_called_once()
    io.admit.assert_called_once()
    assert result.exit_code == 5
    assert result.route is result.assessment is None
    io.evaluate.assert_not_called()
    io.runner.explain.assert_not_called()


def test_s01_05_unvalidated_choice_cannot_be_exported_as_accepted(tmp_path):
    req = request_for(tmp_path)
    io = scripted(req)
    io.validate_plan.side_effect = lambda candidate, inputs: candidate
    result = run(io, req)

    assert result.exit_code == 5 and result.explanation is None
    assert result.explanation_status == "failed"
    assert result.assessment is io.evaluate.return_value
    assert result.route is io.route.return_value
    io.cleanup.assert_called_once_with()


@pytest.mark.parametrize("code", ["setup_failed", "launch_failed"])
def test_s01_03_prelaunch_error_with_empty_trace_has_no_route(tmp_path, code):
    req = request_for(tmp_path)
    io = scripted(req)
    io.runner.gather.side_effect = TurnError(code)
    io.trace.seal.return_value = ()
    io.admit.return_value = m.GatherResult(gathering="incomplete")
    io.route.return_value = decision("R02", "manual_review")

    result = run(io, req)

    assert result.exit_code == 5 and result.diagnostics == (code,)
    assert result.gathering is result.assessment is result.route is None
    assert result.explanation_status == "skipped" and not result.safe_call_summary
    assert io.mock_calls == [
        call.runner.gather(req.scope.payout_id, req.gather_session),
        call.trace.seal(req.scope.run_id),
        call.cleanup(),
    ]


@pytest.mark.parametrize(
    "code, has_calls",
    [
        ("setup_failed", True),
        ("launch_failed", True),
        ("runtime_failed", False),
        ("turn_timeout", False),
        ("invalid_envelope", False),
    ],
)
def test_s01_03_interrupted_gather_still_routes_to_support(tmp_path, code, has_calls):
    req = request_for(tmp_path)
    io = scripted(req)
    io.runner.gather.side_effect = TurnError(code)
    io.trace.seal.return_value = (object(),) if has_calls else ()
    io.admit.return_value = m.GatherResult(gathering="incomplete")
    io.route.return_value = decision("R02", "manual_review")

    result = run(io, req)

    assert (result.gathering, result.route.rule_id, result.exit_code) == ("incomplete", "R02", 3)
    assert code in result.diagnostics
    io.admit.assert_called_once()
    io.cleanup.assert_called_once_with()


def test_s01_04_interrupted_cleanup_preserves_failed_turn_and_decisions(tmp_path):
    req = request_for(tmp_path)
    io = scripted(req)
    io.runner.explain.side_effect = KeyboardInterrupt("unsafe_runner_output")
    io.cleanup.side_effect = KeyboardInterrupt("private_path")
    try:
        result = run(io, req)
    except KeyboardInterrupt:
        pytest.fail("cleanup interrupt escaped the coordinator")

    assert result.exit_code == 5
    assert result.diagnostics == ("runtime_failed", "cleanup_failed")
    assert result.explanation_status == "failed"
    assert result.assessment is io.evaluate.return_value
    assert result.route is io.route.return_value
    io.cleanup.assert_called_once_with()
