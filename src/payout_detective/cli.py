"""Composition root for a single synthetic investigation in OpenShell."""

import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from time import monotonic
from uuid import uuid4

from payout_detective.adapters.contracts import demo_scope
from payout_detective.application.ports import AgentRunner, EvidenceTrace
from payout_detective.application.run import InvestigatePayout
from payout_detective.domain.model import (
    CallRecord,
    InvestigationResult,
    ReaderManifest,
    RunId,
    RunRequest,
    Session,
)
from payout_detective.presentation import (
    diagnostic_finding,
    render,
    safe_calls,
    safe_tool,
)
from payout_detective.workspace import RunWorkspace, run_workspace

RunnerFactory = Callable[..., AgentRunner]


def _prepare(payout_id: str, workspace: RunWorkspace) -> RunRequest:
    scope = demo_scope(uuid4().hex, os.environ.get("PAYOUT_DETECTIVE_REVISION", "A"), payout_id)
    root = Path(os.environ.get("PAYOUT_DETECTIVE_FIXTURE_ROOT", "/evidence"))
    if not root.is_absolute():
        raise ValueError("fixture root must be absolute")
    manifest = ReaderManifest(scope=scope, fixture_root=root, trace_dir=workspace.trace)
    with workspace.manifest.open("x", encoding="utf-8") as target:
        target.write(manifest.model_dump_json())

    start = monotonic()

    def session(path: Path, budget: float) -> Session:
        return Session(
            run_id=scope.run_id,
            workspace=path,
            config=workspace.private / f"{path.name}.json",
            deadline=start + budget,
        )

    return RunRequest(
        scope=scope,
        gather_session=session(workspace.gather, 180),
        explain_session=session(workspace.explain, 360),
    )


def _qa_event(call: CallRecord) -> dict:
    if os.environ.get("PAYOUT_DETECTIVE_QA") != "1":
        return {}
    lookup = call.result
    attempt = {}
    value = None
    if lookup and lookup.source == "internal" and len(lookup.records) == 1:
        value = getattr(lookup.records[0], "provider_payment_id", None)
        if not re.fullmatch(r"pid_[A-Za-z0-9_-]{1,64}", value or ""):
            value = None
        if (call.tool == "get_payout" and call.status == "ok" and call.error_code is None
                and call.retrieved_at is not None and lookup.outcome == "ok"):
            attempt_id = getattr(lookup.records[0], "attempt_id", None)
            if isinstance(attempt_id, str) and re.fullmatch(r"a_[0-9]+", attempt_id):
                attempt["attempt_id"] = attempt_id
    return {
        **attempt,
        "resolved_id": value,
        "coverage": lookup.coverage.model_dump(mode="json") if lookup else None,
        "observations": [
            row.model_dump(mode="json", include={"updated_at", "occurred_at", "received_at",
                                                 "observed_at", "sequence"})
            for row in lookup.records
        ] if lookup else [],
    }


def _qa_detail(assessment) -> dict:
    if os.environ.get("PAYOUT_DETECTIVE_QA") != "1" or assessment is None:
        return {}
    return {
        "ingress_coverage": assessment.ingress_coverage.model_dump(mode="json"),
        "timeline_status": [
            {key: value if value is None or re.fullmatch(r"[a-z_]{1,40}", value)
             else "unsupported" for key, value in row.model_dump(include={"status", "statusDetails"}).items()}
            for row in assessment.timeline
        ],
    }


class _ReportingTrace:
    """Copy only handler metadata when S01 seals the trace after shutdown."""

    def __init__(self, trace: EvidenceTrace) -> None:
        self.trace = trace
        self.events: tuple[dict, ...] = ()

    def seal(self, run_id: RunId) -> tuple[CallRecord, ...]:
        calls = self.trace.seal(run_id)
        self.events = tuple(
            {
                "child_id": call.call_id.partition("_")[0],
                "sequence": call.sequence,
                **_qa_event(call),
                "tool": safe_tool(call.tool),
                "status": call.status,
                "outcome": call.result.outcome if call.result else None,
                **call.model_dump(mode="json", include={"started_at", "retrieved_at"}),
            }
            for call in calls
        )
        return calls


def _investigate(
    request: RunRequest,
    workspace: RunWorkspace,
    runner_factory: RunnerFactory | None,
) -> tuple[InvestigationResult, tuple[dict, ...]]:
    from payout_detective.adapters.trace import FileEvidenceTrace

    if runner_factory is None:
        from payout_detective.adapters.openclaw import OpenClawRunner

        runner_factory = OpenClawRunner

    runner = runner_factory(manifest=workspace.manifest)
    trace = _ReportingTrace(FileEvidenceTrace(request.scope, workspace.trace))
    result = InvestigatePayout(runner, trace).run(request)
    return result, trace.events


_DIAGNOSTICS = {
    "cleanup_failed",
    "shutdown_unconfirmed",
    "shutdown_failed",
    "invalid_trace",
    "turn_interrupted",
    "invalid_ack",
    "internal_unavailable",
    "pending",
    "timeout",
    "ambiguous",
    "not_found",
    "setup_failed",
    "launch_failed",
    "runtime_failed",
    "turn_timeout",
    "gather_failed",
    "assessment_failed",
    "routing_failed",
    "explanation_failed",
    "invalid_envelope",
    "invalid_acknowledgment",
    "missing_lookup",
    "EACCES",
    "ENOENT",
    "read_failed",
    "invalid_plan",
    "stale_token",
    "invalid_emphasis",
    "unsupported_hypothesis",
    "wrong_evidence",
}


def _diagnostic(result: InvestigationResult, events: tuple, started: float) -> str:
    """Select fields explicitly. A future result field must not expand the public surface."""
    scope = result.scope
    assessment = result.assessment
    plan = result.explanation if result.explanation_status == "accepted" else None
    data = {
        "run_id": result.run_id,
        "payout_id": scope.payout_id,
        "as_of": scope.as_of.isoformat().replace("+00:00", "Z"),
        "fixture_revision": scope.fixture_revision,
        "rules_version": scope.rules_version,
        "policy_version": scope.policy_version,
        "gathering": result.gathering,
        "explanation_status": result.explanation_status,
        "exit_code": result.exit_code,
        "elapsed_ms": round((monotonic() - started) * 1000),
        "diagnostics": [d if d in _DIAGNOSTICS else "run_error" for d in result.diagnostics],
        "safe_call_summary": [call.model_dump() for call in safe_calls(result)],
        "handler_events": events,
        "assessment": {
            **_qa_detail(assessment),
            "findings": [diagnostic_finding(finding) for finding in assessment.findings],
            "timeline": [
                entry.model_dump(mode="json", include={"source", "ref", "at"})
                for entry in assessment.timeline
            ],
        }
        if assessment
        else None,
        "route": result.route.model_dump(
            include={
                "rule_id",
                "disposition",
                "primary",
                "supporting",
                "checks",
            }
        )
        if result.route
        else None,
        "explanation": plan.model_dump(include={"emphasis", "hypothesis", "links"})
        if plan
        else None,
    }
    return "PD_RESULT " + json.dumps(data, separators=(",", ":"))


def _error(message: str) -> int:
    with suppress(OSError, ValueError):
        print(message, file=sys.stderr, flush=True)
    return 5


def main(argv: Sequence[str] | None = None, *, runner_factory: RunnerFactory | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", args[0]):
        return _error("Usage  payout-detective PAYOUT_ID")

    started = monotonic()
    result = None
    try:
        with run_workspace() as workspace:
            request = _prepare(args[0], workspace)
            result, events = _investigate(request, workspace, runner_factory)
    except (Exception, KeyboardInterrupt):
        if result is None:
            return _error("Investigation could not finish. No financial verdict.")
        # The coordinator finished and only disposal failed. Preserve both decisions.
        result = result.model_copy(
            update={
                "exit_code": 5,
                "diagnostics": (*result.diagnostics, "cleanup_failed"),
            }
        )

    try:
        print(render(result), flush=True)
        if result.explanation_status in ("failed", "rejected"):
            print(
                f"Warning - Explanation {result.explanation_status}. Showing verified results only.",
                file=sys.stderr,
            )
        if result.exit_code == 5:
            if "cleanup_failed" in result.diagnostics:
                print("Warning - Workspace cleanup failed.", file=sys.stderr)
            else:
                print("Warning - Investigation ended with a run error.", file=sys.stderr)
        if os.environ.get("PAYOUT_DETECTIVE_DIAGNOSTICS") == "1":
            print(_diagnostic(result, events, started), file=sys.stderr, flush=True)
    except (Exception, KeyboardInterrupt):
        return _error("Report output failed.")
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
