"""Capture the real CLI and MCP handlers with scripted OpenClaw turns only."""

import asyncio
import io
import json
import os
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from hashlib import sha256
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from payout_detective import cli
from payout_detective.adapters import openclaw
from payout_detective.application.ports import TurnError
from payout_detective.domain import financial, routing

from .observed_stdio import exchange, transport_flags

# Only process-local equality checks survive across calls, never the private values.
_SEEN = set()


def _fresh(kind, value):
    digest = sha256(f"{kind}:{value}".encode()).digest()
    fresh = digest not in _SEEN
    _SEEN.add(digest)
    return fresh


def _hashes(root, revision):
    result = {}
    for source in ("internal", "provider", "ingress"):
        path = root / source / f"{revision}.json"
        result[source] = sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return result


def _decisions(value):
    return {
        name: sha256(getattr(value, name).model_dump_json().encode()).hexdigest()
        for name in ("assessment", "route") if getattr(value, name) is not None
    }


def _timeout(session):
    # Use the production timeout and process cleanup with a disposable local stub.
    short = session.model_copy(update={"deadline": monotonic() + 0.2})
    return openclaw._execute(
        [sys.executable, "-c", "import time; time.sleep(10)"], "", short,
        {k: os.environ[k] for k in ("SystemRoot", "PATH") if k in os.environ},
    )


def run_case(case: str, tmp_path: Path, *, fixtures: Path, reverse=False, fault=None):
    """One attempt, including early failures. Call serially in a QA host process."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    revision = case if case in tuple("ABCDEF") else "A"
    if fault is None and case in ("H1", "H2"):
        fault = case
    mode = fault if isinstance(fault, str) else getattr(fault, "mode", "")
    counts = dict(gather=0, explain=0, evaluate=0, route=0)
    fresh = {}
    row = dict(
        result=None, wire={}, calls=[], schemas=[], counts=counts, fresh_run=fresh,
        child_stopped=None, hashes_before=_hashes(fixtures, revision),
        before_explanation=None, after_explanation=None, timeout_observed=False,
        fresh_turns=True, scripted=True, malformed_diagnostic=False,
    )
    sessions, roots, secrets = [], [], []
    original_workspace = cli.run_workspace
    evaluate, route = financial.evaluate, routing.route
    investigate = cli.InvestigatePayout.run

    @contextmanager
    def workspace():
        with original_workspace() as work:
            roots.append(work.root)
            fresh.update(workspace=_fresh("workspace", work.root), trace=_fresh("trace", work.trace))
            yield work
        if hasattr(fault, "cleanup"):
            fault.cleanup()

    def observe(fn, name):
        def counted(*args, **kwargs):
            counts[name] += 1
            return fn(*args, **kwargs)
        return counted

    def observed_run(self, request):
        fresh["run"] = _fresh("run", request.scope.run_id)
        if hasattr(fault, "request"):
            request = fault.request(request)
        result = investigate(self, request)
        row["after_explanation"] = _decisions(result)
        return result

    class Scripted(openclaw.OpenClawRunner):
        def _turn(self, session, prompt, *, gather):
            sessions.append(session)
            row["fresh_turns"] &= not any(session.workspace.iterdir())
            if gather:
                counts["gather"] += 1
                row["opening_argument_matches"] = f"payout_id={json.dumps(payout)}." in prompt
                asyncio.run(exchange(self.manifest, payout, row, reverse, mode))
                first = row["wire"].get("get_payout", {}).get("records", [])
                opening = prompt + json.dumps(row["schemas"])
                row["initial_mapping_exposed"] = any(
                    record["provider_payment_id"] in opening for record in first
                )
                row["prompt_sha256"] = sha256(prompt.encode()).hexdigest()
                return "DONE"
            if mode == "H2":
                try:
                    return _timeout(session)
                except TurnError as error:
                    row["timeout_observed"] = error.code == "turn_timeout"
                    row["explanation_stopped"] = error.shutdown_confirmed
                    raise
            # Consume only the actual allowed menu. No route or case lookup here.
            data = json.loads(prompt.split("\n", 1)[1])
            links = [
                [item["check_id"], item["finding_id"], item["refs"]]
                for item in data["evidence_menu"]
            ]
            return json.dumps(dict(
                turn_token=data["turn_token"], emphasis=[], hypothesis="none", links=links,
            ))

        def gather(self, payout_id, session):
            receipt = super().gather(payout_id, session)
            if hasattr(fault, "before_seal"):
                fault.before_seal(self.manifest)
            return fault.gather(receipt) if hasattr(fault, "gather") else receipt

        def explain(self, explanation_input, session):
            counts["explain"] += 1
            secrets.append(explanation_input.turn_token)
            fresh["token"] = _fresh("token", explanation_input.turn_token)
            row["before_explanation"] = _decisions(explanation_input)
            candidate = super().explain(explanation_input, session)
            if hasattr(fault, "explain"):
                return fault.explain(candidate, explanation_input)
            return candidate

    payout = "po_1042"
    stdout, stderr = io.StringIO(), io.StringIO()
    env = {
        "PAYOUT_DETECTIVE_FIXTURE_ROOT": str(fixtures.resolve()),
        "PAYOUT_DETECTIVE_REVISION": revision,
        "PAYOUT_DETECTIVE_DIAGNOSTICS": "1",
        "PAYOUT_DETECTIVE_QA": "1",
        "TMPDIR": str(tmp_path.resolve()),
    }
    with (
        patch.dict(os.environ, env), patch.object(cli, "run_workspace", workspace),
        patch.object(financial, "evaluate", observe(evaluate, "evaluate")),
        patch.object(routing, "route", observe(route, "route")),
        patch.object(cli.InvestigatePayout, "run", observed_run),
        redirect_stdout(stdout), redirect_stderr(stderr),
    ):
        row["exit"] = cli.main([payout], runner_factory=Scripted)

    row["hashes_after"] = _hashes(fixtures, revision)
    row["cleanup"] = bool(roots) and not any(root.exists() for root in roots)
    row["distinct_sessions"] = (
        len({s.workspace for s in sessions}) == len({s.config for s in sessions}) == len(sessions)
    )
    markers = {"MUTATION_SENTINEL", "QA_UNSAFE_MARKER", getattr(fault, "marker", None)} - {None, ""}
    private = [str(root) for root in roots] + secrets
    out, err = stdout.getvalue(), stderr.getvalue()
    row["marker_leak"] = any(m in out or m in err for m in markers)
    row["private_leak"] = any(p in out or p in err for p in private)
    row["report"] = out if not any(s in out for s in [*private, *markers]) else "[redacted]"
    row["warnings"] = []
    observations = []
    for line in err.splitlines():
        if any(s in line for s in [*private, *markers]):
            row["warnings"].append("[redacted]")
        elif line.startswith("PD_RESULT "):
            try:
                observations.append(json.loads(line.removeprefix("PD_RESULT ")))
            except ValueError:
                row["malformed_diagnostic"] = True
        elif line.startswith(("Warning - ", "Investigation ", "Report output ")):
            row["warnings"].append(line)
        else:
            row["warnings"].append("[unrecognized diagnostic]")
    if len(observations) == 1 and isinstance(observations[0], dict):
        row["result"] = observations[0]
    elif observations:
        row["malformed_diagnostic"] = True
    return row
