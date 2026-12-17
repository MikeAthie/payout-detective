from copy import deepcopy
import pytest
from tests.qa import audit as a
from tests.qa import campaign as c


def test_duplicate_and_unmatched_request():
    ts = "2026-12-17T01:00:00Z"
    entry = {"at":ts}
    run = {"started":ts, "finished":"2026-12-17T01:00:02Z", "capture":[entry]}
    assert not a.request_gaps([run], [entry])
    assert a.request_gaps([run, run], [entry])
    assert a.request_gaps([], [entry])
    assert a.request_gaps([{**run,"capture":[]}], [entry])


def test_no_credit_for_unknown_or_changed_evidence():
    one = {"result":{"assessment":{"findings":[{"refs":["ABC"],"value":"sample"}]},
                     "route":{"checks":["x","y"]}, "run_id":"old","elapsed_ms":5}}
    two = deepcopy(one)
    two["result"].update(run_id="fresh",elapsed_ms=99)
    assert a.identical([one,two]) is True
    assert a.identical([one,{}]) is None
    two["result"]["route"]["checks"].reverse()
    assert a.identical([one,two]) is False
    two = deepcopy(one)
    two["result"]["assessment"]["findings"][0]["refs"].pop()
    assert a.identical([one,two]) is False


def test_compound_seal_refuses_truncation(tmp_path):
    for stream in ["offline","live"]:
        c.prepare(tmp_path/stream, {}, ["one"])
        uid = c.begin(tmp_path/stream,"one","X",stream,["S01-01"])
        c.end(tmp_path/stream,uid,{"exit":1})
    c.save(tmp_path/"evidence.json", {"counts":{"official":0}})
    digest = a.freeze(tmp_path, ["evidence.json"])
    assert a.validate(tmp_path, digest)["streams"].keys() == {"offline","live"}
    (tmp_path/"evidence.json").write_text("{}")
    with pytest.raises(ValueError):
        a.validate(tmp_path,digest)


def test_no_unchecked_original_on_retry():
    rows = [{"slot":"r1-A","retry":None,"observation":{"exit":4}},
            {"slot":"r1-A","retry":"r1-A.001","observation":{"exit":0}}]
    assert a.originals(rows)["r1-A"]["exit"] == 4


def test_proof_of_disclosure():
    entry = {"evidence_refs":["P3"],"evidence_times":["2026-12-16T09:00:00Z"],
             "private_marker":False, "mapping_hashes":[], "return_detail":True}
    assert "future" in a.leaks({"case":"C","capture":[entry]})
    assert "prior" in a.leaks({"case":"B","capture":[entry]})
    assert not a.leaks({"case":"A","capture":[entry]})


def test_preflight_supporting_files_before_sealing(tmp_path):
    for stream in ["offline","live"]:
        root = tmp_path / stream
        c.prepare(root, {}, ["solo"])
        uid = c.begin(root,"solo","X",stream,["S01-01"])
        c.end(root,uid,{"exit":0})
    with pytest.raises(FileNotFoundError):
        a.freeze(tmp_path, ["missing.json"])
    assert not list(tmp_path.glob("*/manifest.json"))


def test_audit_never_certifies_missing_capture_or_disclosure():
    row = {"id":"r2-A","requests":5,"flags":[],"cleanup":True,"seconds":12.0}
    info = {"attempts":[row], "request_gaps":{}, "blocked":[], "clock_issues":[],
            "missing_assignments":[], "recorder_errors":0}
    assert a.integrity(info) == "PASS"
    assert a.integrity({**info, "clock_issues":["r2-A"]}) == "UNVERIFIED"
    assert a.integrity({**info, "attempts":[{**row,"requests":0}]}) == "UNVERIFIED"
    assert a.integrity({**info, "attempts":[{**row,"flags":["future"]}]}) == "FAIL"
    assert a.integrity({**info, "attempts":[{**row,"cleanup":False}]}) == "FAIL"


def test_unexpected_new_recorder_rows_invalidate_bundle(tmp_path):
    for stream in ["offline","live"]:
        root = tmp_path / stream
        c.prepare(root, {}, ["solo"])
        uid = c.begin(root,"solo","X",stream,["S01-01"])
        c.end(root,uid,{"exit":0})
    seal = a.freeze(tmp_path, [])
    (tmp_path / "requests.errors.jsonl").write_text("{}\n")
    with pytest.raises(ValueError):
        a.validate(tmp_path,seal)


def test_exact_applicability():
    assert "S05-04" not in a.applicable("r2-A")
    assert "S04-03" in a.applicable("r3-B")
    assert "S02-02" in a.applicable("r2-F")
    assert "S10-03" in a.applicable("r1-D")
    assert "S01-05" not in a.applicable("restricted-A")
    assert "OS-04" in a.applicable("restricted-A")
    assert "OS-05" not in a.applicable("interrupt")
    assert "OS-03" in a.applicable("offline")


def test_f_discovery_tied_to_fixture():
    from hashlib import sha256
    mapped = "pid_random"
    data = {"result":{"handler_events":[{"resolved_id":mapped}],
            "safe_call_summary":[{"tool":"get_payout"},{"tool":"find_webhook_receipts","queried_id":mapped},
                                 {"tool":"get_provider_history","queried_id":mapped}]},
            "capture":[{"initial":True,"mapping_hashes":[]},{"initial":False,
                        "mapping_hashes":[sha256(mapped.encode()).hexdigest()]}]}
    assert all(a.rotation(data,mapped).values())
    assert not a.rotation(data,"pid_other")["from_staged_lookup"]
    data["result"]["safe_call_summary"][1]["queried_id"] = "pid_older"
    assert not a.rotation(data,mapped)["both_readers"]
    assert a.rotation({},mapped)["from_staged_lookup"] is None
