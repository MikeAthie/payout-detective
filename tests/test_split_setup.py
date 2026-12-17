"""Check the split-host instructions without starting a service or downloading files."""
import os
from pathlib import Path
import re
import runpy
import subprocess

ROOT = Path(__file__).resolve().parents[1]
GUIDE = (ROOT / "openshell/README.md").read_text(encoding="utf8")
SETUP = (ROOT / "docs/setup/README.md").read_text(encoding="utf8")
SPLIT = GUIDE.split("### Optional split-host route")[1].split("## Capture and verify")[0]


def test_fresh_guest_initializes_its_own_private_evidence_folder(tmp_path):
    shell = re.search(r"```bash\n(.*?)\n```", GUIDE, re.S)[1]
    prefix = shell.split("printf ", 1)[0]
    assert prefix.splitlines() == [
        "set -eu", "umask 077", "mkdir -p .runs",
        "dest=$(mktemp -d .runs/qualification-XXXXXXXX)",
    ]
    if os.name == "posix":
        for _ in range(2):
            subprocess.run(["sh", "-ec", prefix], cwd=tmp_path, check=True)
        paths = list((tmp_path / ".runs").glob("qualification-*"))
        assert len(paths) == 2
        assert all(p.is_dir() and p.stat().st_mode & 0o077 == 0 for p in paths)


def test_windows_bootstrap_matches_recorder_and_launcher():
    recorder = runpy.run_path(str(ROOT / "runtime/openclaw/record.py"))
    launcher = (ROOT / "runtime/openclaw/serve.ps1").read_text(encoding="utf8")
    terminal = "\n".join(re.findall(r"```powershell\n(.*?)\n```", SPLIT, re.S))
    for key in (r"$env:LOCALAPPDATA\payout-detective\s02", r"ollama\ollama.exe",
                r"manifests\registry.ollama.ai\library\qwen3\4b-instruct", "127.0.0.1:21434"):
        assert key in terminal and key in launcher
    assert "$env:OLLAMA_MODELS = Join-Path $root 'instruct'" in terminal
    assert "$env:OLLAMA_NO_CLOUD = '1'" in terminal
    assert "c43626a8ce01eb4c7b87cc2feca472871ce4acf040c8a3ddccde176e02af8358" in terminal
    # The stock launcher requires a manifest that a clean Windows host lacks.
    ordered = ["Get-FileHash", "Expand-Archive", "OLLAMA_MODELS", "ollama.exe' serve",
               f"pull {recorder['MODEL']}", "Get-FileHash", recorder["DIGEST"],
               "./runtime/openclaw/serve.ps1", "runtime/openclaw/record.py"]
    for step in ordered:
        assert step in terminal, step
        terminal = terminal.split(step, 1)[1]
    assert "Windows" in SETUP.split("## 3. Start local inference")[1].split("**Terminal 1.**")[0]


def test_split_capture_pairs_each_windows_state_with_guest_case():
    order = runpy.run_path(str(ROOT / "tests/integration/collect.py"))["ORDER"]
    section = GUIDE.split("### 2. Run five fresh sandboxes")[1]
    assert "for run in " + " ".join(order) + "; do" in section
    assert 'if [ "${split_host:-0}" = 1 ]' in section
    assert section.index("read -r") < section.index('--case "$run"') < section.index("image_after.json")
    assert '--daemon-state 21434' in section and 'state_$run.json' in section
    assert "'inventory.jsonl'" in SPLIT and 'inventory="$dest/inventory.jsonl"' in section
    assert '--inventory "$inventory"' in section
