"""Distribution and console entry points, independent of the CLI implementation."""

import sys
from importlib.metadata import distribution
from pathlib import Path


def test_private_project_and_console_scripts():
    project = Path(__file__).resolve().parents[1]
    assert Path(sys.prefix).resolve() == project / ".venv"
    installed = distribution("payout-detective")
    assert {ep.name: ep.value for ep in installed.entry_points if ep.group == "console_scripts"} == {
        "payout-detective": "payout_detective.cli:main",
        "payout-detective-mcp": "payout_detective.adapters.tools:main",
    }
    assert not any(".handoff" in p.parts or "fixtures" in p.parts for p in installed.files)
