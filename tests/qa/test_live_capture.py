from tests.qa.live_capture import bind, reconcile_requests, proof, verify_inventory, collect
from tests.qa import campaign as c
import pytest
import json

def test_isolate_request_and_no_raw_prompts():
    p = proof({"messages": [{"role": "tool", "content": '{"ref":"P3","provider_payment_id":"pid_888","at":"2026-12-16T09:00:00Z"}'}]})
    assert "pid_888" not in json.dumps(p)
    assert p["evidence_refs"] == ["P3"]
    assert "2026-12-16T09:00:00Z" in p["evidence_times"]
    assert p["mapping_hashes"]

def test_overlapping_windows_and_late_rows():
    observed = {"started":"2026-12-16T08:00:00Z","finished":"2026-12-16T08:01:00Z"}
    row = {"at":"2026-12-16T08:00:02+00:00"}
    late = {"at":"2026-12-16T08:06:01+00:00"}
    assert bind(observed,[row, late]) == [row]
    assert reconcile_requests([observed,observed],[row,late])["ambiguous"] == [0]
    assert reconcile_requests([observed],[row,late])["unmatched"] == [1]
    assert reconcile_requests([observed],[row]) == {"unmatched":[], "ambiguous":[]}

def test_bad_inventory_and_missing_slots(tmp_path):
    fixtures = {f"{s}/{v}.json": v for s in ("internal","provider","ingress") for v in "ABCDEF"}
    inv = {"files": {k[:-5]:v for k,v in fixtures.items()}, "image_digest": "x", "errors": []}
    verify_inventory(inv,"x",fixtures)
    inv["files"].pop("provider/B")
    with pytest.raises(ValueError):
        verify_inventory(inv,"x",fixtures)
    root = tmp_path / "records"
    c.prepare(root, {}, ["r1-A", "r1-B"])
    with pytest.raises(ValueError):
        c.seal(root)
    def failure():
        raise RuntimeError("do not retain this text")
    with pytest.raises(RuntimeError):
        collect(root, "r1-A", failure)
    assert "do not retain" not in (root / "attempts/r1-A.001.json").read_text()
    assert c.read(root / "attempts/r1-A.001.json")["status"] == "BLOCKED"

def test_post_disclosure_schedule_is_separate_and_explicit():
    from tests.qa.live_capture import slots, retest_slots

    assert retest_slots(["r1-A", "r1-F"]) == ["before", "probes", "r1-A", "r1-F", "after"]
    assert len(slots()) == 26
    for invalid in ([], ["r1-A", "r1-A"], ["unknown"], ["network"]):
        with pytest.raises(ValueError):
            retest_slots(invalid)
