"""S10-05. Exercise S02 process ownership without a model, network or bundled test data."""

import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from payout_detective import cli
from payout_detective.adapters.openclaw import OpenClawRunner

# A local executable stand-in reads only the configuration given to this turn.
_SCRIPT = """
import json, re, sys
from pathlib import Path

fault = sys.argv[1]
settings = json.loads(Path(sys.argv[sys.argv.index("--config") + 1]).read_text())
prompt = sys.stdin.read()
if "mcp" in settings:
    if fault == "gather":
        sys.exit(2)
    from payout_detective.adapters.tools import dispatch
    from payout_detective.adapters.trace import TraceWriter
    from payout_detective.domain.model import ReaderManifest

    path = Path(settings["mcp"]["servers"]["evidence"]["args"][-1])
    m = ReaderManifest.model_validate_json(path.read_bytes())
    writer = TraceWriter(m.scope, m.trace_dir)
    internal = dispatch(m, writer, "get_payout", {"payout_id": m.scope.payout_id})
    if internal.records:
        payment = internal.records[0].provider_payment_id
        for tool in ("get_provider_history", "find_webhook_receipts"):
            dispatch(m, writer, tool, {"provider_payment_id": payment})
    final = "DONE"
elif fault == "explain":
    sys.exit(2)
elif fault == "reject":
    final = "PRIVATE_SENTINEL"
else:
    token = re.search(r'"turn_token"\\s*:\\s*"([^"]+)"', prompt)[1]
    final = json.dumps({"turn_token": token, "emphasis": [], "hypothesis": "none",
                        "links": [["recheck_provider", "provider_outcome", ["U1"]]]})
print(json.dumps({"ok": True, "status": "ok", "final": final}))
"""


@pytest.mark.parametrize(
    ("fault", "exit_code", "turns"),
    [
        ("success", 0, 2),
        ("identity", 2, 1),
        ("gather", 3, 1),
        ("reject", 4, 2),
        ("explain", 4, 2),
        ("cleanup", 5, 2),
    ],
)
def test_s10_05_children_reaped_before_disposal(
    tmp_path, monkeypatch, capsys, fault, exit_code, turns
):
    monkeypatch.setenv(
        "PAYOUT_DETECTIVE_FIXTURE_ROOT", str(Path(__file__).resolve().parents[2] / "fixtures")
    )
    monkeypatch.setenv("PAYOUT_DETECTIVE_REVISION", "B")
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.delenv("PAYOUT_DETECTIVE_DIAGNOSTICS", raising=False)
    observed = []
    popen = subprocess.Popen
    workspace = cli.run_workspace
    stopped = []

    def launch(*args, **kwargs):
        child = popen(*args, **kwargs)
        observed.append(child)
        return child

    @contextmanager
    def check_disposal():
        with workspace() as directory:
            yield directory
            stopped.extend(child.returncode is not None for child in observed)
        if fault == "cleanup":
            raise OSError("PRIVATE_SENTINEL")

    def scripted(*, manifest):
        command = (sys.executable, "-I", "-B", "-c", _SCRIPT, fault)
        return OpenClawRunner(manifest=manifest, command=command)

    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr(cli, "run_workspace", check_disposal)
    payout = "po_missing" if fault == "identity" else "po_1042"
    code = cli.main([payout], runner_factory=scripted)
    out, err = capsys.readouterr()
    assert code == exit_code, (out, err)
    assert stopped == [True] * turns and not list(tmp_path.iterdir())
    assert "PRIVATE_SENTINEL" not in out + err
    assert ("[U1]" in out) == (turns == 2)
    assert ("Warning" in err) == (exit_code in (4, 5))
