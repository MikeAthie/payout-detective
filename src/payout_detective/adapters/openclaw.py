"""One isolated OpenClaw process per turn. Only S06 admits evidence."""

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from payout_detective.adapters.contracts import parse_json
from payout_detective.application import plan
from payout_detective.application.ports import TurnError
from payout_detective.domain.model import (
    ExplanationInput, ExplanationPlan, FrozenModel, PayoutId, Rejection, Session, TurnReceipt,
)

_MODEL = "qwen3:4b-instruct"
_ORIGIN = "http://host.openshell.internal:11434"
_PROMPT = Path("/app/runtime/openclaw/prompt")
_READS = ("get_payout", "get_provider_history", "find_webhook_receipts")


class _Envelope(FrozenModel, extra="ignore"):
    ok: bool
    status: str
    final: str


def _mcp_args(manifest: Path) -> list[str]:
    return ["-m", "payout_detective.adapters.tools", "--manifest", str(manifest)]


def _configuration(endpoint: str, manifest: Path | None) -> dict:
    model = f"ollama/{_MODEL}"
    config = {
        "models": {"mode": "replace", "providers": {"ollama": {
            "baseUrl": endpoint, "api": "ollama", "authHeader": False,
            # Public OpenClaw placeholder. The gateway hostname isn't auto-detected as local.
            "apiKey": "ollama-local",
            "models": [{"id": _MODEL, "name": _MODEL, "contextWindow": 16384,
                        "maxTokens": 2048, "reasoning": False}],
        }}},
        "agents": {"defaults": {
            "model": {"primary": model, "fallbacks": []},
            "models": {model: {"params": {"temperature": 0}}},
            "skills": [], "contextInjection": "never", "skipBootstrap": True,
        }},
        "plugins": {
            "allow": ["ollama", "payout-prompt"], "slots": {"memory": "none"},
            "load": {"paths": [str(_PROMPT)]},
            "entries": {"payout-prompt": {"enabled": True, "hooks": {
                "allowConversationAccess": True, "allowPromptModification": True,
            }}},
        },
        "tools": {"toolSearch": False, "deny": ["*"]},
    }
    if manifest is not None:
        config["tools"].update(allow=["bundle-mcp"], deny=["session_status", "gateway", "presence"])
        config["mcp"] = {"servers": {"evidence": {
            "command": sys.executable, "args": _mcp_args(manifest),
            "toolFilter": {"include": list(_READS)},
        }}}
    return config


def _environment(home: Path, binary: str) -> dict[str, str]:
    env = {
        "HOME": str(home), "OPENCLAW_HOME": str(home),
        "OPENCLAW_STATE_DIR": str(home / "state"),
        "TMPDIR": str(home), "TEMP": str(home), "TMP": str(home),
        "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
        "OLLAMA_NO_CLOUD": "1", "OLLAMA_API_KEY": "ollama-local",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if os.name == "nt":  # Windows host probes only. The workload runs on Linux.
        root = os.environ["SystemRoot"]
        env.update(SystemRoot=root, USERPROFILE=str(home), APPDATA=str(home),
                   LOCALAPPDATA=str(home), PATH=f"{Path(binary).parent};{root}\\System32;{root}")
    return env


def _member(path: Path, leader: int) -> bool:
    try:
        # comm can contain whitespace and parentheses. The following fields
        # are state, parent PID, process group and session, respectively.
        fields = (path / "stat").read_bytes().rsplit(b") ", 1)[1].split()
    except FileNotFoundError:
        return False
    return fields[0] not in (b"Z", b"X") and leader in (int(fields[2]), int(fields[3]))


def _shutdown_linux(process: subprocess.Popen, proc: Path = Path("/proc")) -> bool:
    """OpenShell denies group signals. Verify our fresh session via procfs."""
    deadline = time.monotonic() + 2
    try:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=1)
        while time.monotonic() < deadline:
            entries = [p for p in proc.iterdir() if p.name.isdecimal()]
            if proc / str(os.getpid()) not in entries:
                return False
            remaining = [p for p in entries if _member(p, process.pid)]
            if not remaining:
                return True
            for path in remaining:
                if _member(path, process.pid):
                    try:
                        os.kill(int(path.name), 9)  # SIGKILL on Linux
                    except ProcessLookupError:
                        pass
            time.sleep(0.02)
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return False
    return False


def _shutdown(process: subprocess.Popen) -> bool:
    """Reap the leader and check the entire Linux process group, including MCP."""
    try:
        if os.name == "nt":
            if process.poll() is None:
                result = subprocess.run(
                    [os.environ["SystemRoot"] + r"\System32\taskkill.exe", "/F", "/T",
                     "/PID", str(process.pid)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
                )
                if result.returncode:
                    process.kill()
                    process.wait(timeout=1)
                    return False
            process.wait(timeout=1)
            return True
        return _shutdown_linux(process)
    except (OSError, subprocess.TimeoutExpired):
        return False


def _execute(argv: list[str], prompt: str, session: Session, env: dict[str, str]) -> str:
    try:
        process = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=session.workspace, env=env, start_new_session=os.name == "posix",
        )
    except OSError:
        raise TurnError("launch_failed") from None
    failure = None
    try:
        output, _ = process.communicate(
            prompt.encode(), timeout=max(0, session.deadline - time.monotonic()),
        )
        if process.returncode == 2 or time.monotonic() >= session.deadline:
            failure = "turn_timeout"
        elif process.returncode:
            failure = "runtime_failed"
    except subprocess.TimeoutExpired:
        failure = "turn_timeout"
    except (OSError, KeyboardInterrupt):
        failure = "runtime_failed"
    finally:
        stopped = _shutdown(process)
        for pipe in (process.stdin, process.stdout):
            if pipe and not pipe.closed:
                pipe.close()
    if not stopped:
        raise TurnError(failure or "shutdown_failed", shutdown_confirmed=False)
    if failure:
        raise TurnError(failure)
    try:
        envelope = parse_json(_Envelope, output)
    except (ValueError, RecursionError):
        raise TurnError("invalid_envelope") from None
    if not envelope.ok or envelope.status != "ok":
        raise TurnError("invalid_envelope")
    return envelope.final


_CHECK_FINDING = {
    "verify_return": "provider_outcome",
    "verify_recredit": "merchant_recredit",
    "compare_delivery": "return_receipt",
    "inspect_coverage": "return_receipt",
    "trace_processing": "return_receipt",
    "recheck_provider": "provider_outcome",
    "review_evidence": "provider_outcome",
}


def _explanation_prompt(context: ExplanationInput) -> str:
    findings = {item.id: item for item in context.assessment.findings}
    menu = []
    for check in context.route.checks:
        name = _CHECK_FINDING.get(check.id)
        if name not in findings:
            raise TurnError("setup_failed")
        menu.append({"check_id": check.id, "finding_id": name, "refs": findings[name].refs})
    data = {
        "turn_token": context.turn_token,
        "allowed_hypotheses": [
            label for label in ("none", "missed_update_possible", "processing_delay_possible")
            if plan._allowed_hypothesis(label, findings)
        ],
        "findings": {name: {"rule": item.rule_id, "refs": item.refs}
                     for name, item in findings.items()},
        "evidence_menu": menu,
    }
    return (
        "Return one JSON object. Copy turn_token. Choose emphasis as [] or distinct finding "
        "names to prioritize for support. Choose one hypothesis from allowed_hypotheses. "
        "Use none when no speculation is helpful. "
        "For links, convert every evidence_menu row in order to a three-element array "
        "[check_id, finding_id, refs]. Copy the values exactly, including empty arrays. "
        "The links field must be an array of these arrays. No prose.\n"
        + json.dumps(data, separators=(",", ":"))
    )


@dataclass(frozen=True)
class OpenClawRunner:
    manifest: Path
    command: tuple[str, ...] = ("/usr/local/bin/openclaw",)
    endpoint: str = _ORIGIN

    def _turn(self, session: Session, prompt: str, *, gather: bool) -> str:
        remaining = session.deadline - time.monotonic()
        if not math.isfinite(remaining) or remaining <= 0:
            raise TurnError("turn_timeout")
        if self.endpoint != _ORIGIN and not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", self.endpoint):
            raise TurnError("setup_failed")
        try:
            workspace, config = session.workspace, session.config
            if (not all(p.is_absolute() for p in (workspace, config, self.manifest))
                    or config.resolve().is_relative_to(workspace.resolve())
                    or workspace.is_symlink() or any(workspace.iterdir())):
                raise TurnError("setup_failed")
            home = Path(tempfile.mkdtemp(dir=config.parent))
            settings = _configuration(self.endpoint, self.manifest if gather else None)
            settings["logging"] = {"level": "silent", "file": str(home / "openclaw.log")}
            with config.open("x", encoding="utf-8") as file:
                json.dump(settings, file)
            argv = [
                *self.command, "agent", "exec", "--message-file", "-", "--config", str(config),
                "--cwd", str(workspace), "--code-mode", "direct", "--thinking", "off",
                "--timeout", str(math.ceil(remaining)), "--json",
            ]
            return _execute(argv, prompt, session, _environment(home, self.command[0]))
        except OSError:
            raise TurnError("setup_failed") from None

    def gather(self, payout_id: PayoutId, session: Session) -> TurnReceipt:
        prompt = (
            f"Call get_payout once with payout_id={json.dumps(payout_id)}. Wait for its result. "
            "If exactly one record identifies a provider_payment_id, copy that exact value "
            "to get_provider_history and find_webhook_receipts. Call each once, in order, "
            "even if history is unavailable. Otherwise stop after get_payout. "
            "Never guess or retry. After the reads reply only DONE."
        )
        final = self._turn(session, prompt, gather=True)
        valid = final == "DONE"
        return TurnReceipt(
            run_id=session.run_id, process_ok=True, envelope_ok=True,
            acknowledgment="DONE" if valid else None,
            diagnostics=() if valid else ("invalid_acknowledgment",),
        )

    def explain(self, explanation_input: ExplanationInput, session: Session) -> ExplanationPlan | Rejection:
        final = self._turn(session, _explanation_prompt(explanation_input), gather=False)
        try:
            return parse_json(ExplanationPlan, final)
        except (ValueError, RecursionError):
            return Rejection(reason_code="invalid_plan")
