"""Coordinate one investigation. Only the runner can initiate tool calls."""

from collections.abc import Callable
from dataclasses import KW_ONLY, dataclass, field
from secrets import token_hex

from payout_detective.application import admission, plan
from payout_detective.application.ports import AgentRunner, EvidenceTrace, TurnError
from payout_detective.domain import financial, routing
from payout_detective.domain.model import (
    AcceptedPlan,
    CallRecord,
    CaseScope,
    EvidenceSet,
    ExplanationInput,
    ExplanationPlan,
    ExplanationStatus,
    FinancialAssessment,
    Gathering,
    GatherResult,
    InvestigationResult,
    Rejection,
    RoutingDecision,
    RunRequest,
    TurnReceipt,
)


def _check_context(request: RunRequest) -> None:
    scope = request.scope
    if scope.rules_version != "1" or scope.policy_version != "1":
        raise ValueError("unsupported version")

    gather, explain = request.gather_session, request.explain_session
    for session in (gather, explain):
        if session.run_id != scope.run_id or session.deadline <= 0:
            raise ValueError("invalid session")
    first, second = gather.workspace.resolve(), explain.workspace.resolve()
    configs = {gather.config.resolve(), explain.config.resolve()}
    if first.is_relative_to(second) or second.is_relative_to(first):
        raise ValueError("overlapping workspaces")
    if len(configs) != 2 or any(
        config.is_relative_to(workspace) for workspace in (first, second) for config in configs
    ):
        raise ValueError("configs must be distinct and private")


def _run_turn[**P, T](method: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Normalize failures only while S02 owns the turn. Preserve explicit shutdown state."""
    try:
        return method(*args, **kwargs)
    except TurnError:
        raise
    except (Exception, KeyboardInterrupt):
        raise TurnError("runtime_failed") from None


def _reference_index(evidence: EvidenceSet) -> tuple[str, ...]:
    refs = []
    for lookup in (evidence.internal, evidence.provider, evidence.ingress):
        refs.append(lookup.query_ref)
        refs.extend(record.ref for record in lookup.records)
    return tuple(refs)


@dataclass(frozen=True)
class InvestigatePayout:
    """S10 binds fresh sessions and a trace. S02 shuts down each turn before returning."""

    runner: AgentRunner
    trace: EvidenceTrace
    _: KW_ONLY
    cleanup: Callable[[], None] | None = None
    admit: Callable[[CaseScope, tuple[CallRecord, ...], TurnReceipt], GatherResult] = field(
        default_factory=lambda: admission.admit
    )
    evaluate: Callable[[EvidenceSet, str], FinancialAssessment] = field(
        default_factory=lambda: financial.evaluate
    )
    route: Callable[[Gathering, FinancialAssessment | None, str], RoutingDecision] = field(
        default_factory=lambda: routing.route
    )
    validate_plan: Callable[[ExplanationPlan, ExplanationInput], AcceptedPlan | Rejection] = field(
        default_factory=lambda: plan.validate_plan
    )

    def _gather(self, request: RunRequest) -> tuple[GatherResult, bool]:
        scope = request.scope
        prelaunch_error = None
        try:
            receipt = _run_turn(self.runner.gather, scope.payout_id, request.gather_session)
        except TurnError as error:
            if error.code in {"setup_failed", "launch_failed"}:
                prelaunch_error = error
            receipt = TurnReceipt(
                run_id=scope.run_id,
                process_ok=False,
                envelope_ok=False,
                acknowledgment=None,
                shutdown_confirmed=error.shutdown_confirmed,
                diagnostics=(error.code,),
            )

        # Never snapshot a trace that may still have a writer.
        if not receipt.shutdown_confirmed:
            return GatherResult(
                gathering="incomplete",
                diagnostics=(*receipt.diagnostics, "shutdown_unconfirmed"),
            ), False

        try:
            calls = self.trace.seal(scope.run_id)
        except ValueError:
            return GatherResult(
                gathering="invalid",
                diagnostics=(*receipt.diagnostics, "invalid_trace"),
            ), True

        # A recorded lookup proves gathering started, even if S02 reported a setup error.
        if prelaunch_error is not None and not calls:
            raise prelaunch_error

        gathered = self.admit(scope, calls, receipt)
        evidence = gathered.evidence
        if (gathered.gathering == "complete") != (evidence is not None):
            raise ValueError("inconsistent admission")
        if evidence is not None and (evidence.scope != scope or not receipt.process_ok):
            raise ValueError("evidence does not belong to a successful run")
        if receipt.diagnostics:
            diagnostics = tuple(dict.fromkeys((*receipt.diagnostics, *gathered.diagnostics)))
            gathered = gathered.model_copy(update={"diagnostics": diagnostics})
        return gathered, True

    def _assess(self, evidence: EvidenceSet) -> FinancialAssessment:
        scope = evidence.scope
        assessment = self.evaluate(evidence, scope.rules_version)
        if assessment.scope != scope or assessment.rules_version != scope.rules_version:
            raise ValueError("wrong assessment context")
        return assessment

    def _route(
        self,
        gathering: Gathering,
        assessment: FinancialAssessment | None,
        policy: str,
    ) -> RoutingDecision:
        route = self.route(gathering, assessment, policy)
        allowed = {
            "complete": ("R03", "R04", "R05"),
            "identity_unresolved": ("R01",),
            "incomplete": ("R02",),
            "invalid": ("R02",),
        }
        if route.policy_version != policy or route.rule_id not in allowed[gathering]:
            raise ValueError("inconsistent route")
        return route

    def _explain(
        self,
        request: RunRequest,
        evidence: EvidenceSet,
        assessment: FinancialAssessment,
        route: RoutingDecision,
    ) -> AcceptedPlan | Rejection:
        inputs = ExplanationInput(
            turn_token=token_hex(16),
            assessment=assessment,
            route=route,
            reference_index=_reference_index(evidence),
        )
        candidate = _run_turn(self.runner.explain, inputs, request.explain_session)
        if isinstance(candidate, Rejection):
            return candidate
        return self.validate_plan(candidate, inputs)

    def run(self, request: RunRequest) -> InvestigationResult:
        """Keep completed stages on failure. Teardown takes precedence over all exits."""
        scope = request.scope
        gathered = assessment = route = explanation = None
        status: ExplanationStatus = "skipped"
        diagnostics: tuple[str, ...] = ()
        exit_code = 5
        stage = "setup"
        try:
            _check_context(request)
            stage = "gather"
            gathered, stopped = self._gather(request)
            diagnostics = gathered.diagnostics
            if gathered.evidence is not None:
                stage = "assessment"
                assessment = self._assess(gathered.evidence)
            stage = "routing"
            route = self._route(gathered.gathering, assessment, scope.policy_version)

            if assessment is None:
                if stopped:
                    exit_code = 2 if gathered.gathering == "identity_unresolved" else 3
            else:
                stage = "explanation"
                status = "failed"
                choice = self._explain(request, gathered.evidence, assessment, route)
                if isinstance(choice, Rejection):
                    diagnostics += (choice.reason_code,)
                    status, exit_code = "rejected", 4
                elif isinstance(choice, AcceptedPlan):
                    explanation = choice
                    status, exit_code = "accepted", 0
                else:
                    raise ValueError("unvalidated explanation")
        except TurnError as error:
            # An empty prelaunch failure has no gathering or routing result.
            diagnostics += (error.code,)
            if not error.shutdown_confirmed:
                diagnostics += ("shutdown_unconfirmed",)
            elif stage == "explanation":
                exit_code = 4
        except Exception:
            # Do not return exception text, which may include trace paths or raw payloads.
            diagnostics += (f"{stage}_failed",)
        finally:
            if self.cleanup is not None:
                try:
                    self.cleanup()
                except (Exception, KeyboardInterrupt):
                    diagnostics += ("cleanup_failed",)
                    exit_code = 5

        return InvestigationResult(
            run_id=scope.run_id,
            scope=scope,
            gathering=gathered.gathering if gathered else None,
            assessment=assessment,
            route=route,
            explanation_status=status,
            explanation=explanation,
            exit_code=exit_code,
            diagnostics=diagnostics,
            safe_call_summary=gathered.safe_call_summary if gathered else (),
        )
