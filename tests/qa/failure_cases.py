"""Fault injection for the blind QA run, without comparing business outcomes."""
import json
import re
import sys
from contextlib import ExitStack
from unittest.mock import patch

from payout_detective import cli
from payout_detective.adapters import openclaw
from tests.qa import runner

CASES = {
    "fault-isolation": ["S01-01", "S06-03", "S10-05"],
    "fault-malformed-plan": ["S02-03", "S10-04", "S10-05"],
    "fault-broken-envelope": ["S02-03", "S10-04", "S10-05"],
    "fault-explain-shutdown": ["S01-03", "S02-03", "S10-04", "S10-05"],
    "fault-gather-shutdown": ["S01-03", "S02-03", "S06-03", "S10-05"],
    "fault-rejected-cleanup": ["S01-04", "S10-04", "S10-05"],
    "fault-unknown-policy": ["S10-05"],
    "fault-before-manifest": ["S10-05"],
}


def _event_seen(text):
    return bool(re.search(r"\b(?:P[123]|payment_returned)\b", text))


class _Fault:
    marker = "QA_UNSAFE_MARKER"

    def __init__(self, name, observation):
        self.name = name
        self.details = observation
        self.identities = {}

    def request(self, request):
        self.identities = {
            "scope": request.scope,
            "run": request.scope.run_id,
            "gather": request.gather_session.workspace,
            "explain": request.explain_session.workspace,
        }
        if self.name == "fault-unknown-policy":
            self.details.update(phase="setup", injected=True)
            scope = request.scope.model_copy(update={"policy_version": "unknown"})
            return request.model_copy(update={"scope": scope})
        return request

    def before_seal(self, manifest):
        self.identities["trace"] = json.loads(manifest.read_bytes())["trace_dir"]

    def gather(self, receipt):
        if self.name == "fault-gather-shutdown":
            # The actual reader has stopped. Only the confirmation is withheld.
            self.details.update(phase="gather", injected=True)
            return receipt.model_copy(update={"shutdown_confirmed": False})
        return receipt

    def explain(self, candidate, inputs):
        self.identities["token"] = inputs.turn_token
        return candidate

    def cleanup(self):
        if self.name == "fault-rejected-cleanup":
            # The P03 hook runs after real disposal, so no private files survive.
            self.details["cleanup_injected"] = True
            raise OSError(self.marker)


def capture(name, tmp_path, fixtures):
    """Exercise one boundary. Keep real MCP reads and use a local JSON child for S02."""
    if name not in CASES:
        raise KeyError(name)
    details = {"injected": False, "seal_called": False}
    fault = _Fault(name, details)
    prior = None
    if name == "fault-isolation":
        baseline = _Fault("baseline", {})
        prior = runner.run_case("A", tmp_path, fixtures=fixtures, fault=baseline)
        details.update(phase="new_session", injected=True, prior_event_seen={})

    exchange = runner.exchange
    seal = cli._ReportingTrace.seal
    prompt = openclaw._explanation_prompt
    explain = openclaw.OpenClawRunner.explain
    shutdown = openclaw._shutdown

    async def observed_exchange(manifest, payout, row, reverse, mode):
        try:
            return await exchange(manifest, payout, row, reverse, mode)
        finally:
            details["mcp_stopped"] = row["child_stopped"]
            if prior is not None:
                details["prior_event_seen"]["wire"] = _event_seen(json.dumps(row["wire"]))

    def observed_seal(trace, run_id):
        details.update(seal_called=True, mcp_stopped_before_seal=details.get("mcp_stopped"))
        calls = seal(trace, run_id)
        if prior is not None:
            details["prior_event_seen"]["trace"] = any(
                _event_seen(call.model_dump_json()) for call in calls
            )
        return calls

    def observed_prompt(inputs):
        value = prompt(inputs)
        if prior is not None:
            details["prior_event_seen"]["prompt"] = _event_seen(value)
        return value

    def before_manifest(*args):
        details.update(phase="setup", injected=True)
        raise OSError(fault.marker)

    def observed_shutdown(process):
        stopped = shutdown(process)
        details.update(shutdown_checked=True, stub_exit=process.poll(),
                       process_stopped=stopped and process.returncode is not None)
        details["injected"] = details["process_stopped"] and details["stub_exit"] == 0
        # Return a failed confirmation only after attempting real process cleanup.
        if name == "fault-explain-shutdown":
            return False
        return stopped

    def local_explanation(agent, inputs, session):
        details["phase"] = "explanation"
        if name == "fault-broken-envelope":
            envelope = json.dumps({"unexpected": fault.marker})
        else:
            envelope = json.dumps({"ok": True, "status": "ok", "final": "{" + fault.marker})
        command = (sys.executable, "-I", "-c", "import sys;sys.stdin.read();print(sys.argv[1])",
                   envelope)
        stub = openclaw.OpenClawRunner(manifest=agent.manifest, command=command)
        with patch.object(openclaw, "_shutdown", observed_shutdown):
            return explain(stub, inputs, session)

    with ExitStack() as hooks:
        hooks.enter_context(patch.object(runner, "exchange", observed_exchange))
        hooks.enter_context(patch.object(cli._ReportingTrace, "seal", observed_seal))
        hooks.enter_context(patch.object(openclaw, "_explanation_prompt", observed_prompt))
        if name == "fault-before-manifest":
            hooks.enter_context(patch.object(cli, "_prepare", before_manifest))
        if name in {"fault-malformed-plan", "fault-broken-envelope",
                    "fault-rejected-cleanup", "fault-explain-shutdown"}:
            hooks.enter_context(patch.object(openclaw.OpenClawRunner, "explain", local_explanation))
        row = runner.run_case("B" if prior else "A", tmp_path, fixtures=fixtures, fault=fault)

    if prior is not None:
        row["prior_run"] = prior
        details["distinct"] = {k: v != fault.identities.get(k) if k in fault.identities else None
                               for k, v in baseline.identities.items()}
        details["prior_event_seen"]["terminal"] = _event_seen(
            json.dumps([row["report"], row["warnings"], row["result"]])
        )
    row["fault"] = details
    row["subcase"] = name
    if not details["injected"]:
        row["blocked_reason"] = "fault_not_reached"
    return row
