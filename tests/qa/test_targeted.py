"""Acceptance controls for the CAP-01 post-disclosure comparison."""

import pytest

from tests.qa import targeted


def test_verify_original_and_fixed_before_opening_key(monkeypatch, tmp_path):
    seen = []

    def verify(path, digest):
        seen.append(path)
        if path == tmp_path / "fixed":
            raise ValueError("unsealed")
        return {}

    monkeypatch.setattr(targeted.audit, "validate", verify)
    monkeypatch.setattr(targeted.qa1, "load_key", lambda k: pytest.fail("premature key access"))
    with pytest.raises(ValueError, match="unsealed"):
        targeted.score(tmp_path / "old", "original", tmp_path / "fixed", "new", "unused", "hash")
    assert seen == [tmp_path / "old", tmp_path / "fixed"]


def test_proof_needs_one_successful_direct_comparison_per_run():
    item = {"check": "common.attempt_id", "status": "PASS"}
    before = {"mode": "live", "case": "A", "rows": [item]}
    assert targeted.proof(before) == "PASS"
    for rows in ([], [item, item], [dict(item, status="UNVERIFIED")]):
        assert targeted.proof(dict(before, rows=rows)) == "UNVERIFIED"
    assert targeted.proof(dict(before, rows=[dict(item, status="FAIL")])) == "FAIL"


def test_schedule_does_not_relabel_a_subset_as_a_full_pass():
    data = dict(
        live=["before", "probes", *["r1-" + k for k in "ABCDEF"], "after"], offline=list("ABCDEF")
    )
    targeted.check_schedule(data)
    for stream in data:
        values = data[stream]
        for wrong in [values[:-1], list(reversed(values)), values + values]:
            with pytest.raises(ValueError):
                targeted.check_schedule({**data, stream: wrong})
