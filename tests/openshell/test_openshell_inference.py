"""OS-03. A model failure may never be treated as synthetic U1."""

import runpy
from pathlib import Path

import pytest

OS = Path(__file__).resolve().parents[2] / "openshell"


def test_offline_control_requires_observed_failure():
    check = runpy.run_path(str(OS/"qualify.py"))["check_offline"]
    valid = dict(gathering="incomplete", assessment=None, explanation_status="skipped",
                 route={"rule_id":"R02"}, exit_code=3, safe_call_summary=[], diagnostics=["runtime_failed"])
    check(valid, 3)
    for change in (dict(gathering="complete"), dict(exit_code=0), dict(diagnostics=[]),
                   dict(safe_call_summary=[{"refs":["U1"]}]), dict(assessment={}),
                   dict(explanation_status="accepted"), dict(route={"rule_id":"R04"})):
        with pytest.raises(ValueError):
            check({**valid, **change}, 3)


def test_model_inventory_must_match_selected_pin():
    check = runpy.run_path(str(OS/"qualify.py"))["check_model"]
    tag = {"name": "qwen3:4b", "digest":"a"*64}
    assert check([tag], "qwen3:4b", "a"*64) == "a"*64
    with pytest.raises(ValueError):
        check([tag], "qwen3:4b", "b"*64)
    with pytest.raises(ValueError):
        check([tag], "a-hosted-model", "a"*64)


def test_runtime_model_matches_observed_recorder():
    module = runpy.run_path(str(OS/"qualify.py"))
    assert module["MODEL_NAME"] == "qwen3:4b-instruct"
    assert module["MODEL"] == "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
