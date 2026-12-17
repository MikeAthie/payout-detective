"""Only AgentRunner is scripted. The CLI still launches real collaborators."""

import asyncio
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from unittest.mock import patch

from payout_detective.application.ports import TurnError
from payout_detective.domain.model import ExplanationPlan, TurnReceipt

from .live import check_handlers
from .oracle import check_finding, check_report, check_result, check_safe_text
from .transport import FIXTURES, exchange


def candidate(case, token):
    # Spec examples, independent of the assessment and of routing.
    links = (
        ("verify_return", "provider_outcome", ("P3",)),
        ("verify_recredit", "merchant_recredit", ()),
        ("compare_delivery", "return_receipt", ("P3", "WQ1")),
    )
    hypothesis = "missed_update_possible"
    if case in ("B", "C"):
        support = "U1" if case == "B" else "P2"
        links = (("recheck_provider", "provider_outcome", (support,)),)
        hypothesis = "none"
    elif case == "D":
        links = links[:2] + (("inspect_coverage", "return_receipt", ("P3", "WQ1")),)
        hypothesis = "none"
    elif case == "E":
        links = links[:2] + (("trace_processing", "return_receipt", ("W2",)),)
        hypothesis = "processing_delay_possible"
    elif case == "G":
        hypothesis = "paid MUTATION_SENTINEL"
    return ExplanationPlan(turn_token=token, emphasis=(), hypothesis=hypothesis, links=links)


class ScriptedRunner:
    def __init__(self, manifest, case, omit):
        self.manifest = manifest
        self.case = case
        self.omit = omit
        self.workspaces = []
        self.wire = {}
        self.token = None

    def gather(self, payout_id, session):
        assert payout_id == "po_1042"
        self.workspaces.append(session.workspace)
        if self.case == "H-gather":
            raise TurnError("timeout")
        self.wire = asyncio.run(exchange(self.manifest, reverse=self.case == "F", omit=self.omit))
        return TurnReceipt(
            run_id=session.run_id, process_ok=True, envelope_ok=True, acknowledgment="DONE",
        )

    def explain(self, explanation_input, session):
        self.workspaces.append(session.workspace)
        self.token = explanation_input.turn_token
        if self.case == "H-explain":
            raise TurnError("timeout")
        return candidate(self.case, self.token)


def run_case(case, tmp_path, *, omit=None, on_validated=None):
    from payout_detective import cli
    from payout_detective.domain import financial

    tmp_path.mkdir(exist_ok=True)
    revision = case if case in ("A", "B", "C", "D", "E", "F") else "A"
    environment = {
        "PAYOUT_DETECTIVE_FIXTURE_ROOT": str(FIXTURES),
        "PAYOUT_DETECTIVE_REVISION": revision,
        "PAYOUT_DETECTIVE_DIAGNOSTICS": "1",
        "TMPDIR": str(tmp_path),
    }
    runners = []

    def factory(*, manifest):
        runners.append(ScriptedRunner(manifest, case, omit))
        return runners[-1]

    stdout, stderr = io.StringIO(), io.StringIO()
    decisions = []
    evaluate = financial.evaluate

    def observe(*args, **kwargs):
        decisions.append(evaluate(*args, **kwargs))
        return decisions[-1]

    with (
        patch.dict(os.environ, environment),
        patch.object(cli, "InvestigatePayout", partial(cli.InvestigatePayout, evaluate=observe)),
        redirect_stdout(stdout), redirect_stderr(stderr),
    ):
        status = cli.main(["po_1042"], runner_factory=factory)

    runner, = runners
    assert not runner.manifest.exists()
    interrupted = case == "H-gather" or omit is not None
    # Check S07 output independently even if a later layer rejects the mutant.
    assert len(decisions) == (0 if interrupted else 1)
    for decision in decisions:
        for row in decision.findings:
            check_finding(case, row.id, row.value, row.rule_id, row.refs)
    assert len(set(runner.workspaces)) == len(runner.workspaces) == (1 if interrupted else 2)
    assert not any(path.exists() for path in runner.workspaces)
    lines = stderr.getvalue().splitlines()
    assert lines and lines[-1].startswith("PD_RESULT "), (status, lines)
    assert sum(line.startswith("PD_RESULT ") for line in lines) == 1
    result = json.loads(lines[-1].removeprefix("PD_RESULT "))
    assert result["exit_code"] == status
    if runner.token:
        assert runner.token not in stdout.getvalue() + stderr.getvalue()
    check_safe_text("\n".join(lines[:-1]))
    if case in ("G", "H-explain"):
        assert "warning" in (stdout.getvalue() + "\n".join(lines[:-1])).lower()
    if omit:
        assert set(runner.wire) == {"get_payout", "get_provider_history", "find_webhook_receipts"} - {omit}
        assert omit not in [row["tool"] for row in result["safe_call_summary"]]
    if case == "C":
        assert "P3" not in json.dumps(runner.wire)
    payment = None if interrupted else runner.wire["get_payout"]["records"][0]["provider_payment_id"]
    check_result("H-gather" if interrupted else case, result, stdout.getvalue(), payment)
    if case in ("A", "B", "F") and not interrupted:
        check_handlers(case, result, payment)
        check_report(case, stdout.getvalue(), payment=payment)
    if on_validated is not None:
        on_validated(stdout.getvalue())
    return result, runner.token


def inject_paid(monkeypatch, mutation):
    from payout_detective import cli
    from payout_detective.domain.financial import evaluate

    observed = []
    if mutation == "renderer":
        render = cli.render

        def false_sentence(result):
            observed.append("renderer")
            return render(result) + "\nThe beneficiary was paid."

        monkeypatch.setattr(cli, "render", false_sentence)
    else:
        def false_finding(*args, **kwargs):
            assessment = evaluate(*args, **kwargs)
            findings = tuple(
                item.model_copy(update={"value": "paid"}) if item.id == "provider_outcome" else item
                for item in assessment.findings
            )
            observed.append("evaluator")
            return assessment.model_copy(update={"findings": findings})

        monkeypatch.setattr("payout_detective.domain.financial.evaluate", false_finding)
    return observed
