"""S02-01..03. Exercise the process boundary without shell or model access."""

import json
import os
from pathlib import Path
import sys
import time

import pytest

from payout_detective.adapters import openclaw
from payout_detective.adapters.contracts import demo_scope
from payout_detective.application.ports import TurnError
from payout_detective.domain.model import (
    Check, ExplanationInput, ExplanationPlan, FinancialAssessment, Finding,
    Rejection, RoutingDecision, Session, UnknownCoverage,
)

NAMES = ["get_payout", "get_provider_history", "find_webhook_receipts"]
PLAN = {
    "turn_token": "fresh", "emphasis": [], "hypothesis": "none",
    "links": [["recheck_provider", "provider_outcome", ["U1"]]],
}


def explanation():
    return ExplanationInput(
        turn_token="fresh",
        assessment=FinancialAssessment(
            scope=demo_scope("sensitive-run", "B"), rules_version="1", timeline=(),
            findings=(Finding(id="provider_outcome", value="unverified",
                              reason_code="unavailable", rule_id="F05", refs=("U1",)),),
            ingress_coverage=UnknownCoverage(kind="unknown"),
        ),
        route=RoutingDecision(policy_version="1", rule_id="R04", disposition="keep_open",
                              primary="Operations", supporting=None,
                              checks=(Check(id="recheck_provider", team="Operations"),)),
        reference_index=("U1",),
    )


def session(root, phase="gather", seconds=30):
    workspace = root / phase
    workspace.mkdir()
    return Session(workspace=workspace, config=root / (phase + ".json"),
                   deadline=time.monotonic() + seconds, run_id="sensitive-run")


def runner(root, code):
    return openclaw.OpenClawRunner(manifest=root / "private-manifest.json",
                                   command=(sys.executable, "-I", "-c", code))


def envelope(final):
    return json.dumps({"ok": True, "status": "ok", "final": final})


def emit(raw):
    return f"import sys; print('RAW', file=sys.stderr); print({raw!r})"


def test_two_fresh_execs(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENCLAW_CONFIG_PATH", "unsafe")
    monkeypatch.setenv("NODE_OPTIONS", "unsafe")
    monkeypatch.setenv("HTTPS_PROXY", "unsafe")
    monkeypatch.setenv("OLLAMA_API_KEY", "unsafe")
    code = """
import json, os, pathlib, sys
p = pathlib.Path
a = sys.argv[1:]
assert a[:2] == ['agent', 'exec'] and '--json' in a
assert a[a.index('--message-file')+1] == '-'
assert a[a.index('--code-mode')+1] == 'direct'
assert int(a[a.index('--timeout')+1]) > 0
assert p(a[a.index('--cwd')+1]) == p.cwd()
assert not list(p.cwd().iterdir())
assert 'unsafe' not in os.environ.values()
assert os.environ.get('OLLAMA_API_KEY') == "ollama-local"
assert not any('KEY' in key or 'TOKEN' in key for key in os.environ if key != 'OLLAMA_API_KEY')
p(a[a.index('--config')+1]).with_suffix('.record').write_text(json.dumps(
    [sys.stdin.read(), os.environ['HOME'], os.environ['OPENCLAW_STATE_DIR']]))
print(json.dumps({'ok':True,'status':'ok','final': 'DONE' if p.cwd().name == 'gather' else %r}))
""" % json.dumps(PLAN)
    agent = runner(tmp_path, code)
    gather, explain = session(tmp_path), session(tmp_path, "explain")
    assert agent.gather("po_1042", gather).acknowledgment == "DONE"
    assert agent.explain(explanation(), explain) == ExplanationPlan.model_validate_json(json.dumps(PLAN))
    inputs = []
    for phase in [gather, explain]:
        inputs.append(json.loads(phase.config.with_suffix(".record").read_text()))
        cfg = json.loads(phase.config.read_text())
        assert cfg["logging"]["level"] == "silent"
        assert Path(cfg["logging"]["file"]).parent == Path(inputs[-1][1])
        defaults = cfg["agents"]["defaults"]
        assert defaults["contextInjection"] == "never"
        assert defaults["model"] == {"primary": "ollama/qwen3:4b-instruct", "fallbacks": []}
        assert not cfg["tools"]["toolSearch"]
        assert set(cfg["models"]["providers"]) == {"ollama"}
        backend = cfg["models"]["providers"]["ollama"]
        assert backend["baseUrl"] == "http://host.openshell.internal:11434"
        assert backend["api"] == "ollama"
        assert backend["apiKey"] == "ollama-local" and backend["authHeader"] is False
        if phase is gather:
            [server] = cfg["mcp"]["servers"].values()
            assert server["toolFilter"]["include"] == NAMES
            assert server["command"] == sys.executable
            assert server["args"] == ["-m", "payout_detective.adapters.tools", "--manifest",
                                      str(tmp_path / "private-manifest.json")]
        else:
            assert "mcp" not in cfg and cfg["tools"]["deny"] == ["*"]
    first, second = inputs
    assert first[1] != second[1] and first[2] != second[2]
    assert "po_1042" in first[0]
    assert not any(key in first[0] for key in ["pid_", "case A", "P3", "WQ1", "U1", "return", "R03"])
    for prompt, *_ in inputs:
        assert not any(key in prompt for key in ["sensitive-run", "fixture_revision", str(tmp_path)])
    assert '"turn_token":"TOKEN"' not in second[0]
    assert all(key in second[0] for key in ["fresh", "U1", "recheck_provider", "F05"])
    choices = json.loads(second[0].splitlines()[-1])
    assert choices == {
        "turn_token": "fresh", "allowed_hypotheses": ["none"],
        "findings": {"provider_outcome": {"rule": "F05", "refs": ["U1"]}},
        "evidence_menu": [{"check_id": "recheck_provider", "finding_id": "provider_outcome",
                           "refs": ["U1"]}],
    }
    assert all(key not in second[0] for key in ("timeline", "ingress_coverage", "reference_index"))
    assert '["recheck_provider","provider_outcome",["U1"]]' not in second[0]


@pytest.mark.parametrize("raw", [
    "RAW", "{}", "[]", '{"ok":true,"status":"ok","final":"DONE","final":"RAW"}',
    '{"ok":1,"status":"ok","final":"DONE"}', '{"ok":true,"status":"error","final":"DONE"}',
    '{"ok":true,"status":"ok","final":{}}', envelope("DONE") + "RAW",
])
def test_bad_envelope_is_a_runtime_failure(raw, tmp_path):
    with pytest.raises(TurnError) as error:
        runner(tmp_path, emit(raw)).explain(explanation(), session(tmp_path))
    assert str(error.value) == "invalid_envelope"
    assert error.value.shutdown_confirmed


@pytest.mark.parametrize("final", ["RAW", "[]", '{"turn_token": "RAW", ' + json.dumps(PLAN)[1:],
                                    json.dumps(dict(PLAN, extra="RAW"))])
def test_bad_plan_is_a_rejection(final, tmp_path):
    result = runner(tmp_path, emit(envelope(final))).explain(explanation(), session(tmp_path))
    assert result == Rejection(reason_code="invalid_plan")


@pytest.mark.parametrize("final", ["DONE\n", "done", "RAW"])
def test_ack_must_be_literal(final, tmp_path):
    result = runner(tmp_path, emit(envelope(final))).gather("po_1042", session(tmp_path))
    assert result.acknowledgment is None
    assert result.diagnostics == ("invalid_acknowledgment",)
    assert final not in str(result)


@pytest.mark.parametrize(("code", "diagnostic"), [
    ("raise SystemExit(1)", "runtime_failed"),
    ("raise SystemExit(2)", "turn_timeout"),
    ("import time; time.sleep(20)", "turn_timeout"),
])
def test_deadline_or_crash(tmp_path, code, diagnostic):
    phase = session(tmp_path, seconds=1)
    with pytest.raises(TurnError) as error:
        runner(tmp_path, code).gather("po_1042", phase)
    assert error.value.code == diagnostic and error.value.shutdown_confirmed
    assert time.monotonic() < phase.deadline + 4


def test_shutdown_not_confirmed(tmp_path, monkeypatch):
    monkeypatch.setattr(openclaw, "_shutdown", lambda process: False)
    with pytest.raises(TurnError) as error:
        runner(tmp_path, emit(envelope("DONE"))).gather("po_1042", session(tmp_path))
    assert error.value.code == "shutdown_failed" and not error.value.shutdown_confirmed


def test_expired_deadline_never_starts(tmp_path):
    phase = session(tmp_path, seconds=-1)
    with pytest.raises(TurnError, match="turn_timeout"):
        runner(tmp_path, "raise SystemExit(1)").gather("po_1042", phase)
    assert not phase.config.exists()


def test_private_config_cannot_be_inherited(tmp_path):
    phase = session(tmp_path)
    phase.config.write_text("unsafe")
    with pytest.raises(TurnError, match="setup_failed"):
        runner(tmp_path, emit(envelope("DONE"))).gather("po_1042", phase)
    assert phase.config.read_text() == "unsafe"

def _process(tmp_path, pid, state, group, sid=None):
    directory = tmp_path / str(pid)
    directory.mkdir()
    (directory / "stat").write_text(
        f"{pid} (node ) worker) {state} 42 {group} {sid or group} 0 0 0"
    )
    return directory / "stat"


def test_strict_linux_shutdown_reaped_and_only_zombies(tmp_path, monkeypatch):
    from unittest.mock import Mock
    process = Mock(pid=103)
    process.poll.return_value = 0
    _process(tmp_path, os.getpid(), "R", 99)
    _process(tmp_path, 106, "Z", 103)
    _process(tmp_path, 107, "S", 104)
    monkeypatch.setattr(os, "killpg", Mock(side_effect=PermissionError), raising=False)
    monkeypatch.setattr(os, "kill", Mock(side_effect=AssertionError))
    assert openclaw._shutdown_linux(process, tmp_path)
    os.killpg.assert_not_called()


def test_strict_linux_shutdown_tracks_mcp_until_exit(tmp_path, monkeypatch):
    from unittest.mock import Mock
    process = Mock(pid=103)
    process.poll.return_value = 0
    _process(tmp_path, os.getpid(), "R", 99)
    child = _process(tmp_path, 108, "S", 108, 103)
    _process(tmp_path, 109, "S", 101)

    def stop(pid, sig):
        assert pid == 108 and int(sig) == 9
        child.unlink()
    monkeypatch.setattr(os, "kill", stop)
    assert openclaw._shutdown_linux(process, tmp_path)
    assert not child.exists()


def test_strict_linux_residual_or_hidden_process_fails_closed(tmp_path, monkeypatch):
    from unittest.mock import Mock
    process = Mock(pid=103)
    process.poll.return_value = 0
    assert not openclaw._shutdown_linux(process, tmp_path)
    _process(tmp_path, os.getpid(), "R", 99)
    _process(tmp_path, 108, "S", 103)
    monkeypatch.setattr(os, "kill", Mock(side_effect=PermissionError))
    assert not openclaw._shutdown_linux(process, tmp_path)


@pytest.mark.parametrize("confirmed", [False, True])
def test_interrupt_reports_real_shutdown(tmp_path, monkeypatch, confirmed):
    from unittest.mock import Mock
    fake = Mock(stdin=None, stdout=None)
    fake.communicate.side_effect = KeyboardInterrupt
    monkeypatch.setattr(openclaw.subprocess, "Popen", Mock(return_value=fake))
    cleanup = Mock(return_value=confirmed)
    monkeypatch.setattr(openclaw, "_shutdown", cleanup)
    with pytest.raises((TurnError, KeyboardInterrupt)) as error:
        runner(tmp_path, "").gather("po_1042", session(tmp_path))
    cleanup.assert_called_once_with(fake)
    assert isinstance(error.value, TurnError)
    assert error.value.shutdown_confirmed is confirmed
    assert error.value.code == "runtime_failed"


@pytest.mark.parametrize(("rule", "value", "check", "allowed"), [
    ("F08", "no_match_in_window", "compare_delivery", ["none", "missed_update_possible"]),
    ("F07", "recorded", "trace_processing", ["none", "processing_delay_possible"]),
    ("F09", "unverified", "inspect_coverage", ["none"]),
])
def test_menu_only_uses_current_findings(rule, value, check, allowed):
    base = explanation()
    def finding(name, code, state, refs):
        return Finding(id=name, value=state, reason_code="reason", rule_id=code, refs=refs)
    findings = (
        finding("provider_outcome", "F04", "returned", ("current",)),
        finding("return_receipt", rule, value, ("receipt", "query")),
        finding("merchant_recredit", "F10", "unverified", ()),
        finding("status_mismatch", "F06", "confirmed", ("current", "local")),
    )
    checks = tuple(Check(id=name, team="team") for name in ("verify_return", "verify_recredit", check))
    data = base.model_copy(update={
        "assessment": base.assessment.model_copy(update={"findings": findings}),
        "route": base.route.model_copy(update={"checks": checks}),
    })
    menu = json.loads(openclaw._explanation_prompt(data).splitlines()[-1])
    assert menu["allowed_hypotheses"] == allowed
    assert menu["evidence_menu"] == [
        {"check_id": "verify_return", "finding_id": "provider_outcome", "refs": ["current"]},
        {"check_id": "verify_recredit", "finding_id": "merchant_recredit", "refs": []},
        {"check_id": check, "finding_id": "return_receipt", "refs": ["receipt", "query"]},
    ]
    assert "links" not in menu and "emphasis" not in menu and "hypothesis" not in menu
    assert "U1" not in json.dumps(menu)
    altered = data.model_copy(update={"assessment": data.assessment.model_copy(update={
        "findings": findings[:-1] + (finding("status_mismatch", "F06", "unestablished", ()),)
    })})
    assert json.loads(openclaw._explanation_prompt(altered).splitlines()[-1])["allowed_hypotheses"] == ["none"]


def _comparable_opening(body):
    """Ignore OpenClaw's leading transport clock only on the analyst instruction."""
    from copy import deepcopy
    import re

    canonical = deepcopy(body)
    for message in canonical["messages"]:
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            message["content"] = re.sub(
                r"^\[(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{4}-\d{2}-\d{2} "
                r"(?:[01]\d|2[0-3]):[0-5]\d (?:UTC|CST|CDT)\] "
                r"(?=Call get_payout once with payout_id=)",
                "", message["content"], count=1,
            )
    return canonical


def test_opening_comparison_ignores_only_transport_time():
    from copy import deepcopy

    raw = '[Wed 2026-12-16 21:56 CST] Call get_payout once with payout_id="po_unit".'
    original = {"messages": [{"role": "user", "content": raw}], "tools": ["get_payout"]}
    later = deepcopy(original)
    later["messages"][0]["content"] = raw.replace("21:56", "21:57")
    assert _comparable_opening(original) == _comparable_opening(later)
    assert original["messages"][0]["content"] == raw
    for variant in (raw.replace("po_unit", "po_other"), raw + " pid_secret",
                    "extra " + raw, raw.replace("Wed", "Untrusted")):
        changed = deepcopy(original)
        changed["messages"][0]["content"] = variant
        assert _comparable_opening(original) != _comparable_opening(changed)
    changed = deepcopy(original)
    changed["tools"].append("extra")
    assert _comparable_opening(original) != _comparable_opening(changed)
    for role in ("system", "tool"):
        a, b = deepcopy(original), deepcopy(later)
        a["messages"][0]["role"] = b["messages"][0]["role"] = role
        assert _comparable_opening(a) != _comparable_opening(b)


@pytest.mark.skipif(not os.getenv("S02_OPENCLAW"), reason="requires private Node and OpenClaw")
def test_actual_openclaw_schema_and_mapping(tmp_path, monkeypatch):
    import http.server
    import secrets
    import threading

    monkeypatch.setattr(openclaw, "_PROMPT", Path(__file__).resolve().parents[2] / "runtime/openclaw/prompt")
    calls = []
    targets = []


    class Endpoint(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, value):
            body = (json.dumps(value) + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            targets.append(self.path)
            self.send_error(404)

        def do_POST(self):
            targets.append(self.path)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/api/chat":
                self.send_error(404)
                return
            calls.append(body)
            names = [tool["function"]["name"] for tool in body.get("tools", [])]
            msg = {"role": "assistant", "content": ""}
            replies = [m for m in body["messages"] if m["role"] == "tool"]
            if not names:
                msg["content"] = json.dumps(PLAN)
            elif len(replies) == 3 or len(calls) > 8:
                msg["content"] = "DONE"
            else:
                name = next(n for n in names if n.endswith(NAMES[len(replies)]))
                args = {"payout_id": "po_1042"}
                if replies:
                    import re
                    args = {"provider_payment_id": re.search(
                        r"pid_[a-f0-9]+", replies[0]["content"]
                    ).group()}
                msg["tool_calls"] = [{"function": {"name": name, "arguments": args}}]
            self.respond({"model": "qwen3:4b-instruct", "message": msg, "done": True, "done_reason": "stop"})

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            agent = openclaw.OpenClawRunner(
                manifest=tmp_path / "private-manifest.json",
                command=(os.environ["S02_NODE"], os.environ["S02_OPENCLAW"]),
                endpoint=f"http://127.0.0.1:{server.server_port}",
            )
            monkeypatch.setattr(openclaw, "_mcp_args",
                                lambda manifest: [str(Path(__file__).with_name("probe.py")), str(manifest)])
            prompts = []
            initials = []
            for i in range(2):
                mapping = "pid_" + secrets.token_hex(5)
                (tmp_path / "mapping").write_text(mapping)
                begin = len(calls)
                result = agent.gather("po_1042", session(tmp_path, f"gather-{i}", 120))
                assert result.acknowledgment == "DONE"
                for body in calls[begin:]:
                    functions = [tool["function"] for tool in body["tools"]]
                    assert len(functions) == 3
                    for name in NAMES:
                        [fn] = [f for f in functions if f["name"].endswith(name)]
                        arg = "payout_id" if name == "get_payout" else "provider_payment_id"
                        assert list(fn["parameters"]["properties"]) == [arg]
                        assert fn["parameters"]["required"] == [arg]
                first = calls[begin]
                canonical = _comparable_opening(first)
                initials.append(canonical)
                prompts.append([m["content"] for m in canonical["messages"] if m["role"] == "user"])
                assert "po_1042" in str(prompts[-1])
                for hidden in [mapping, "pid_7K2M", "case A", "case F", "private-manifest",
                               "sensitive-run", tmp_path.name, "WQ1", "P3"]:
                    assert hidden not in str(first)
                observed = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
                assert observed == [
                    ["get_payout", {"payout_id": "po_1042"}],
                    ["get_provider_history", {"provider_payment_id": mapping}],
                    ["find_webhook_receipts", {"provider_payment_id": mapping}],
                ]
                (tmp_path / "calls").unlink()
            assert prompts[0] == prompts[1]
            assert initials[0] == initials[1]
            begin = len(calls)
            plan = agent.explain(explanation(), session(tmp_path, "explain", 120))
            assert isinstance(plan, ExplanationPlan)
            assert len(calls) == begin + 1
            assert not calls[-1].get("tools")
            assert set(targets) <= {"/api/tags", "/api/show", "/api/chat"}
        finally:
            server.shutdown()
            thread.join()

@pytest.fixture
def private_recorder(tmp_path):
    import http.server
    import importlib.util
    import threading

    path = Path(__file__).resolve().parents[2] / "runtime/openclaw/record.py"
    spec = importlib.util.spec_from_file_location("probe_record", path)
    record = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(record)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), record.Recorder) as server:
        server.inventory_path = tmp_path / "inventory.jsonl"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()

@pytest.mark.skipif(os.getenv("S02_LOCAL_PROBE") != "1", reason="requires private daemon and OpenClaw")
def test_model_directs_probe(tmp_path, monkeypatch, private_recorder):
    """Real model, real OpenClaw, test-only MCP. Never use evidence on the host."""
    import secrets

    monkeypatch.setattr(openclaw, "_PROMPT", Path(__file__).resolve().parents[2] / "runtime/openclaw/prompt")
    monkeypatch.setattr(openclaw, "_mcp_args",
                        lambda manifest: [str(Path(__file__).with_name("probe.py")), str(manifest)])
    agent = openclaw.OpenClawRunner(
        manifest=tmp_path / "private-manifest.json",
        command=(os.environ["S02_NODE"], os.environ["S02_OPENCLAW"]),
        endpoint=private_recorder,
    )
    mapping = "pid_" + secrets.token_hex(5)
    (tmp_path / "mapping").write_text(mapping)
    receipt = agent.gather("po_1042", session(tmp_path, seconds=180))
    assert receipt.acknowledgment == "DONE"
    observed = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
    assert observed[0] == ["get_payout", {"payout_id": "po_1042"}]
    assert sorted(observed[1:]) == sorted([
        ["get_provider_history", {"provider_payment_id": mapping}],
        ["find_webhook_receipts", {"provider_payment_id": mapping}],
    ])
    # Match the production correlation grammar and all six S07 finding slots.
    # This second turn uses synthetic findings, independent of the stdio double.
    from payout_detective.application.plan import validate_plan
    from payout_detective.domain.model import AcceptedPlan

    base = explanation()
    findings = (
        Finding(id="internal_status", value="completed", reason_code="internal_view",
                rule_id="F01", refs=("L1",)),
        *base.assessment.findings,
        Finding(id="status_mismatch", value="unestablished", reason_code="mismatch_unestablished",
                rule_id="F06", refs=("U1", "L1")),
        Finding(id="return_receipt", value="unverified", reason_code="no_confirmed_return",
                rule_id="F09", refs=("U1", "WQ1")),
        *(Finding(id=name, value="unverified", reason_code="outside_scope", rule_id="F10", refs=())
          for name in ("beneficiary_credit", "merchant_recredit")),
    )
    context = base.model_copy(update={
        "turn_token": secrets.token_hex(16),
        "assessment": base.assessment.model_copy(update={"findings": findings}),
        "reference_index": ("L1", "U1", "WQ1"),
    })
    plan = agent.explain(context, session(tmp_path, "explain", 180))
    assert isinstance(plan, ExplanationPlan)
    assert plan.turn_token == context.turn_token
    assert plan.links == (("recheck_provider", "provider_outcome", ("U1",)),)
    assert isinstance(validate_plan(plan, context), AcceptedPlan)

    rows = [json.loads(line) for line in (tmp_path / "inventory.jsonl").read_text().splitlines()]
    assert rows[0]["payout_id"] == "po_1042" and rows[0]["initial_leaks"] == []
    assert rows[-1]["tool_count"] == 0 and all(row["tool_count"] == 3 for row in rows[:-1])
