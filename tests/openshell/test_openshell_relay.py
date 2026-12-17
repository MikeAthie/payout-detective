"""OS-03. Keep the optional, private QEMU relay off public interfaces."""

import runpy
from pathlib import Path

import pytest


def test_relay_is_loopback_only_and_targets_recorder():
    module = runpy.run_path(str(Path(__file__).resolve().parents[2] / "openshell/relay.py"))
    assert module["listen"]("wsl") == ("127.0.0.1", 31434)
    assert module["listen"]("guest") == ("127.0.0.1", 11434)
    assert module["RECORDER"] == ("127.0.0.1", 11434)
    assert module["NAT"] == ("10.0.2.2", 31434)
    with pytest.raises(ValueError):
        module["listen"]("public")
