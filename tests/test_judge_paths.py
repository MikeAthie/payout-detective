"""Judge paths require no live credentials, daemon or gateway."""
from pathlib import Path
import json
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_automated_benchmark():
    from demo.benchmark import load_rows, summarize

    rows = load_rows()
    result = summarize(rows)
    assert result["completed"] == 18
    assert result["lookups"] == 54
    assert result["warm_median_ms"] == 34359
    assert result["checks"] == 42
    assert result["first_ms"] == 33295
    assert result["cases"] == 6


@pytest.mark.parametrize("field,value", [
    ("elapsed_ms", -2), ("elapsed_ms", True), ("slot", "r3-A"),
    ("calls", ["get_payout"] * 3), ("checks", ["resend"]),
    ("start", "warm"), ("mapped", False),
])
def test_invalid_benchmark_samples(field, value):
    from demo.benchmark import load_rows, summarize

    rows = load_rows()
    rows[0][field] = value
    with pytest.raises(ValueError):
        summarize(rows)
    with pytest.raises(ValueError):
        summarize(rows[:-1])


@pytest.mark.parametrize("case,claim", [
    ("A", "The provider recorded a return. [P3]"),
    ("B", "Recheck the provider. [U1]"),
])
def test_real_offline_note(case, claim):
    result = subprocess.run([sys.executable, "-m", "demo.investigate", case], cwd=ROOT,
                            text=True, capture_output=True, timeout=60, check=True)
    assert "scripted" in result.stdout.lower()
    assert claim in result.stdout
    assert "Do not resend" in result.stdout
    assert "PD_RESULT" not in result.stdout
    assert "turn_token" not in result.stdout
    assert "Run " not in result.stdout
    assert not result.stderr
