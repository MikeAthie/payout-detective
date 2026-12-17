"""Keep setup instructions executable without starting an investigation."""

from pathlib import Path
import re
import runpy
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs/setup/README.md"
REPLAY = GUIDE.with_name("reproduce.py")


def test_quickstart_matches_the_offline_rehearsal():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "(docs/setup/README.md)" in readme
    commands = runpy.run_path(str(REPLAY))["COMMANDS"]
    assert "\n".join(" ".join(cmd) for cmd in commands) in readme
    assert commands[0][:3] == ("uv", "sync", "--locked")
    assert commands[-1] == ("uv", "run", "--offline", "--no-sync", "python", "-m", "pytest", "-q", "-rs")


def test_setup_links_and_no_private_paths():
    for page in (GUIDE, ROOT / "README.md"):
        body = page.read_text(encoding="utf-8")
        assert not re.search(r"(?i)(?:[a-z]:[/\\]users[/\\]|/home/|/Users/|\.handoff)", body)
        for link in re.findall(r"\]\(([^)#]+)", body):
            if not link.startswith("https://"):
                target = (page.parent / link).resolve()
                assert target.is_relative_to(ROOT) and target.is_file(), link


def test_rehearsal_uses_a_new_environment_and_stops_at_first_failure(tmp_path, monkeypatch):
    replay = runpy.run_path(str(REPLAY))
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "existing-environment")
    probes = {"S02_OLLAMA_PROBE", "S02_OPENCLAW", "S02_LOCAL_PROBE", "S02_NODE"}
    for key in probes:
        monkeypatch.setenv(key, "1")
    calls = []

    def fail_sync(command, *, cwd, env, check):
        assert cwd == tmp_path
        unexpected = (probes | {"UV_PROJECT_ENVIRONMENT"}).intersection(env)
        assert check and not unexpected
        calls.append(command)
        raise subprocess.CalledProcessError(2, command)

    monkeypatch.setattr(subprocess, "run", fail_sync)
    with pytest.raises(subprocess.CalledProcessError):
        replay["check"](tmp_path)
    assert calls == [replay["COMMANDS"][0]]


def test_working_copy_excludes_private_and_generated_files(tmp_path):
    replay = runpy.run_path(str(REPLAY))
    source = tmp_path / "source"
    destination = tmp_path / "copy"
    destination.mkdir()
    public = {
        "README.md", "uv.lock", "src/payout_detective/cli.py", "tests/test_setup.py",
        "demo/index.html", "demo/trial.html", "demo/verify.py", "demo/benchmark.py",
        "demo/investigate.py", "demo/evidence.json", "demo/benchmark.json",
        "tests/qa/overview.html", "runtime/openclaw/prompt/index.mjs", ".gitattributes", ".github/workflows/offline.yml",
    }
    private = {"demo/private.json", ".handoff/notes.md", ".venv/pyvenv.cfg", ".env", "tests/__pycache__/a.pyc"}
    for name in public | private:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    replay["copy_inputs"](source, destination, public | private)
    assert {p.relative_to(destination).as_posix() for p in destination.rglob("*") if p.is_file()} == public


def test_live_guide_matches_the_local_model_recorder():
    recorder = runpy.run_path(str(ROOT / "runtime/openclaw/record.py"))
    guide = GUIDE.read_text(encoding="utf-8")
    assert recorder["MODEL"] in guide
    assert recorder["DIGEST"] in guide
    assert 'python3 runtime/openclaw/record.py --log .runs/inventory.jsonl' in guide
    assert f"ollama pull {recorder['MODEL']}\n" in guide
    launcher = runpy.run_path(str(ROOT / "openshell/qualify.py"))
    assert launcher["MODEL_NAME"] == recorder["MODEL"]
    assert launcher["MODEL"] == recorder["DIGEST"]


def test_live_guide_covers_the_launcher_without_starting_a_sandbox():
    usage = subprocess.check_output(
        [sys.executable, "-B", "openshell/qualify.py", "--help"], cwd=ROOT, text=True, timeout=10
    )
    for option in ("--image", "--probe-series", "--case"):
        assert option in usage
    cases = re.search(r"--case \{([^}]+)\}", usage)
    assert cases and set(cases[1].split(",")) == {"A", "F", "B", "denied", "restored"}
    guide = GUIDE.read_text(encoding="utf-8")
    prefix = "python3 openshell/qualify.py --image pd:live "
    commands = ["--probe-series", "--case A", "--case F", "--case B", "--case denied", "--case restored"]
    assert [line.removeprefix(prefix) for line in guide.splitlines() if line.startswith(prefix)] == commands
