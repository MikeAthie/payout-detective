"""Acceptance checks for the published, offline evidence verifier."""

import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "demo" / "verify.py"
CAPTURE = SCRIPT.with_name("evidence.json")


def test_judge_command_needs_no_dependencies_or_special_cwd(tmp_path):
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT)], cwd=tmp_path,
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    for detail in ("R03", "EACCES", "U1", "restored", "16 -> 15 -> 16", "offline"):
        assert detail in result.stdout


def test_no_recording_secrets_or_machine_identifiers():
    data = CAPTURE.read_text(encoding="utf-8")
    for marker in ("run_id", "sandbox_id", "token", "cli_pid", "request_sha256",
                   "Users", "/home/", "localhost", "127.0.", "Run "):
        assert marker not in data
    assert "<" not in data  # Safe to include in the local JSON script element.


@pytest.mark.parametrize("path,value", [
    ("runs.A.calls.1.queried_id", "guessed"),
    ("runs.F.calls.2.queried_id", "pid_7K2M"),
    ("runs.F.initial_leaks", ["provider"]),
    ("runs.B.calls.1.error_code", "EACCES"),
    ("runs.B.route.rule_id", "R02"),
    ("runs.A.explain_tools", 1),
    ("runs.denied.provider_grant", True),
    ("runs.denied.probe.sha256", "0" * 64),
    ("runs.denied.probe.write_error", 0),
    ("runs.denied.reader_errno", 0),
    ("runs.denied.landlock.skipped", 1),
    ("runs.denied.landlock.applied", 16),
    ("runs.denied.exit_code", 0),
    ("runs.denied.route.primary", "Payments Operations"),
    ("runs.denied.note", "Provider unavailable."),
    ("runs.restored.policy_hash", "0" * 64),
    ("runs.restored.note", "Send another payment."),
    ("runs.restored.cleanup", False),
    ("runs.restored.probe.sha256", "0" * 64),
    ("runs.A.reader_network_denied", False),
    ("controls.offline.endpoint_off.fallback", True),
    ("controls.network.reader_network_denied", False),
    ("controls.interrupt.interruption_cleanup", False),
])
def test_tampered_observations_fail(path, value):
    verify = runpy.run_path(str(SCRIPT))["verify"]
    data = json.loads(CAPTURE.read_text(encoding="utf-8"))
    parent = data
    *keys, key = path.split(".")
    for part in keys:
        parent = parent[int(part)] if part.isdigit() else parent[part]
    assert parent[key] != value
    parent[key] = value
    with pytest.raises(ValueError):
        verify(data, ROOT)


@pytest.mark.parametrize("name", ["fixtures/provider/A.json", "openshell/policy.yaml"])
def test_modified_sources_are_rejected(tmp_path, name):
    import shutil

    for folder in ("fixtures", "openshell"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    source = tmp_path / name
    source.write_text("{}", encoding="utf-8")
    verify = runpy.run_path(str(SCRIPT))["verify"]
    data = json.loads(CAPTURE.read_text(encoding="utf-8"))
    with pytest.raises(ValueError):
        verify(data, tmp_path)


@pytest.mark.parametrize("case", ["A", "F", "B", "denied", "restored"])
def test_prints_exact_recorded_note_after_check(case):
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT), "--note", case],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == json.loads(CAPTURE.read_text(encoding="utf-8"))["runs"][case]["note"]
    assert "recorded" in result.stderr.lower()


def test_invalid_capture_fails_closed_under_optimization(tmp_path):
    import shutil

    copied = tmp_path / "verify.py"
    shutil.copyfile(SCRIPT, copied)
    (tmp_path / "evidence.json").write_text('{"runs": {}, "runs": {}}', encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-O", str(copied), "--note", "A"],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode != 0
    assert result.stdout == ""
    assert "duplicate" in result.stderr.lower()
