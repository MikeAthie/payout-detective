"""P04 design controls. Capture itself never evaluates business answers."""
import json
from pathlib import Path

import pytest

from tests.qa.admission_cases import CASES, capture
from tests.qa.campaign import OWNERS, save

DATA = Path(__file__).resolve().parents[2] / "fixtures"


def test_coverage():
    assert {item for checks in CASES.values() for item in checks} == set(OWNERS["P04"].split())


@pytest.mark.parametrize("name", CASES)
def test_single_fault(name, tmp_path):
    row = capture(name, tmp_path, DATA)
    save(tmp_path / "projection.json", row)
    assert row["cleanup"] and str(tmp_path) not in json.dumps(row)
    slug = name.removeprefix("adm-")
    if slug.startswith("write-"):
        assert row["writer_stopped"] and row["mapping_hidden"]
        assert row["sealed_status"] == ([] if slug == "write-initial" else ["pending"])
        return
    assert row["child_stopped"] and row["hashes_before"] == row["hashes_after"]
    assert not row["private_leak"] and not row["marker_leak"]
    assert row["result"] and row["result"]["exit_code"] == row["exit"]
    if slug in ("missing", "ambiguous", "late-internal", "internal-offline"):
        first = row["wire"]["get_payout"]
        assert first["records"] == [] and first["reason_code"]
        assert len(row["calls"]) == 1 and "pid_" not in row["report"]
        assert first["outcome"] == {
            "missing": "not_found", "ambiguous": "ambiguous",
            "late-internal": "not_found", "internal-offline": "unavailable",
        }[slug]
    if slug.startswith("bad-") or slug in ("missing-extra", "ambiguous-extra"):
        challenge = row["challenge"]
        assert challenge["sent"] and challenge["is_error"] and not challenge["records_exposed"]
    if slug.startswith("receipt-"):
        actual = row["wire"]["find_webhook_receipts"]["records"]
        refs = [rec["ref"] for rec in actual]
        if slug == "receipt-repeat":
            assert refs == ["W1", "W2", "W3"]
        elif slug in ("receipt-event", "receipt-boundary"):
            assert "W2" in refs
        else:
            assert refs == ["W1"]
    if slug.startswith("trace-"):
        assert row["trace_changed"] and row["original_preserved"]
        assert "challenge" not in row
    if slug == "bad-id":
        assert len(row["calls"]) == 2
    if slug == "trace-future":
        assert not row["wire_has_p3"] and row["mutated_trace_has_p3"]
    if slug in ("missing", "ambiguous", "late-internal"):
        assert row["result"]["gathering"] == "identity_unresolved"
    elif slug in ("forward", "reverse", "trace-identical", "partial", "at-internal") or slug.startswith("receipt-"):
        assert row["result"]["gathering"] == "complete"
        if slug == "trace-identical":
            refs = [event["ref"] for event in row["result"]["assessment"]["timeline"]]
            assert len(refs) == len(set(refs))
        if slug == "partial":
            assert row["result"]["assessment"]["ingress_coverage"]["completeness"] == "partial"
        return
    else:
        assert row["result"]["gathering"] in ("invalid", "incomplete")
    assert row["counts"]["evaluate"] == row["counts"]["explain"] == 0
    assert row["result"]["assessment"] is None
