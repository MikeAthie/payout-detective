"""Fictional cases only. No key, model or campaign access."""
from copy import deepcopy
import json

import pytest
from tests.qa import audit, campaign as c, report


def frozen(tmp_path, monkeypatch, *, fail=False, coverage=None, control=None):
    base = tmp_path / "fiction"
    offline = ["x", "blocked", "skipped", "empty"] if fail else ["x"]
    c.prepare(base / "offline", {"candidate": "fake1"}, offline)
    c.prepare(base / "live", {"candidate": "fake2"}, ["r1-X", "r2-X", "probe"])
    for stream, slots in (("offline", offline), ("live", ["r1-X", "r2-X", "probe"])):
        root = base / stream
        for slot in slots:
            mode = "control" if slot == "probe" else stream
            who = "OS-01" if mode == "control" else "S01-01"
            uid = c.begin(root, slot, "X", mode, [who], command="fake --synthetic")
            if slot in ("blocked", "skipped"):
                c.end(root, uid, {"failure": "no service"}, "BLOCKED" if slot == "blocked" else "NOT RUN")
                continue
            obs = {"result": {"elapsed_ms": 300}, "value": 1, "exit": 0, "cleanup": True,
                   "daemon": {"start_kind": "cold" if slot == "r1-X" else "warm"}}
            if fail and slot == "r1-X":
                c.end(root, uid, dict(obs, value=2))
                uid = c.begin(root, slot, "X", mode, [who], retry=uid)
            c.end(root, uid, obs)
    coverage_data = {"requests": 10, "missing_assignments": [], "request_gaps": {},
                     "clock_issues": [], "recorder_errors": 0,
                     "attempts": [{"id": key, "requests": 5, "flags": []}
                                  for key in ["r1-X", "r2-X"]]}
    c.save(base / "coverage.json", {**coverage_data, **(coverage or {})})
    seal = audit.freeze(base, ["coverage.json"])
    checks = {"checks": {"OS-01": "PASS"}, "issues": [],
              "capture_integrity": "PASS", "rotation":{}, "repeat_agreement": {"X":True}, "restored_A_agreement": True,
              "rotated_agreement": True}
    monkeypatch.setattr(audit, "controls", lambda *args: deepcopy({**checks, **(control or {})}))
    monkeypatch.setattr(audit, "applicable", lambda slot: ["OS-01"] if slot=="probe" else ["S01-01"], raising=False)
    monkeypatch.setattr(report, "live_slots", lambda: ["r1-X", "r2-X", "probe"])
    monkeypatch.setattr(c, "schedule", lambda: {"r1-X":"X","r2-X":"X"})
    monkeypatch.setattr(c, "coverage", lambda: {"S01-01":{"owner":"team"}, "OS-01":{"owner":"ops"}})
    return base, seal


def adapter(row):
    assert row["mode"] != "control"
    if row["slot"] == "empty":
        return {}, {}
    actual = row["observation"]["value"]
    return {"count": 1}, {"count":actual}


def build(base, seal, **opts):
    return report.build(base, seal, adapter, key_digest="2"*64, required_offline={"x"}, **opts)


def test_seal_verification_precedes_adapter(tmp_path, monkeypatch):
    base, seal = frozen(tmp_path, monkeypatch)
    (base/"live/attempts/r2-X.001.json").write_text("{}")
    with pytest.raises(ValueError):
        report.build(base, seal, lambda _: pytest.fail("read key before validation"))


def test_mixed_outcomes_per_attempt_with_non_replacing_retry(tmp_path, monkeypatch):
    base, seal = frozen(tmp_path, monkeypatch, fail=True)
    data = build(base, seal)
    rows = {item["id"]: item for item in data["attempts"]}
    assert data["status"] == "FAIL"
    assert rows["r1-X.001"]["status"] == "FAIL"
    assert rows["r1-X.002"]["retry"] == "r1-X.001"
    assert rows["r1-X.002"]["status"] == "PASS"
    assert rows["r1-X.001"]["seconds"] == 0.3 and rows["r1-X.001"]["round"] == 1
    assert rows["blocked.001"]["status"] == "BLOCKED"
    assert rows["skipped.001"]["status"] == "NOT RUN"
    assert rows["empty.001"]["status"] == "UNVERIFIED"
    assert data["timings"]["cold"]["count"] == 1
    assert data["timings"]["warm"]["count"] == 1
    assert data["totals"]["live"]["PASS"] == 2
    assert data["totals"]["offline"]["PASS"] == 1
    assert data["controls"]["checks"]["OS-01"] == "PASS"
    assert "status" not in data["index"]["S01-01"]
    out = tmp_path / "separate"
    report.write(base, out, data)
    audit.validate(base, seal)
    assert json.loads((out / "comparison.json").read_text()) == data
    text = (out / "summary.md").read_text()
    for token in ("no service", "r1-X.001", "r1-X.002", "live/attempts/r1-X.001.json",
                  "fake --synthetic", "team", "BLOCKED", "NOT RUN", "UNVERIFIED", "count"):
        assert token in text
    assert str(base) not in text


@pytest.mark.parametrize("coverage,control,status", [
    ({"clock_issues":["r1-X"]}, {}, "UNVERIFIED"),
    ({"request_gaps":{"unmatched":[2]}}, {}, "UNVERIFIED"),
    ({"recorder_errors":3}, {}, "UNVERIFIED"),
    ({"missing_assignments":["S01-01"]}, {}, "UNVERIFIED"),
    ({"attempts":[{"id":"r1-X","flags":["foreign_mapping"]}]}, {}, "FAIL"),
    ({}, {"repeat_agreement":{"X":False}}, "FAIL"),
    ({}, {"restored_A_agreement":None}, "UNVERIFIED"),
    ({}, {"checks":{"OS-01":"FAIL"}}, "FAIL"),
    ({}, {"checks":{}}, "UNVERIFIED"),
    ({}, {"capture_integrity":"FAIL"}, "FAIL"),
    ({}, {"capture_integrity":"UNVERIFIED"}, "UNVERIFIED"),
    ({}, {"rotation":{"r1-F":{"initially_hidden": False}}}, "FAIL"),
    ({}, {"rotation":{"r2-F":{"both_readers":None}}}, "UNVERIFIED"),
])
def test_integrity_and_control_gates(tmp_path, monkeypatch, coverage, control, status):
    base, seal = frozen(tmp_path, monkeypatch, coverage=coverage, control=control)
    assert build(base, seal)["status"] == status


def test_all_mapped_attempts_match_but_scope_is_incomplete(tmp_path, monkeypatch):
    base, seal = frozen(tmp_path, monkeypatch)
    assert build(base, seal)["status"] == "PASS"
    assert report.build(base, seal, adapter)["status"] == "UNVERIFIED"
    result = report.build(base, seal, adapter, key_digest="1"*64, required_offline={"x","absent"})
    assert result["status"] == "UNVERIFIED"
    assert "absent" in json.dumps(result["issues"])


def test_separate_destination_and_private_data(tmp_path, monkeypatch):
    base, seal = frozen(tmp_path, monkeypatch)
    data = build(base, seal)
    with pytest.raises(ValueError):
        report.write(base, base / "offline" / "grades", data)
    out = tmp_path / "first"
    report.write(base, out, data)
    with pytest.raises(FileExistsError):
        report.write(base, out, data)
    next(r for r in data["attempts"] if r["rows"])["rows"][0]["expected"] = "/home/person/private.json"
    with pytest.raises(ValueError):
        report.write(base, tmp_path / "invalid", data)
    assert not (tmp_path / "invalid").exists()


def test_required_checks_apply_without_guessing(tmp_path, monkeypatch):
    base, seal = frozen(tmp_path, monkeypatch)
    def required(record):
        assert record["mode"] != "control"
        return ("count","missing_field")
    data = build(base, seal, required_for=required)
    assert data["status"] == "UNVERIFIED"
    assert data["totals"]["live"] == {"UNVERIFIED":2}
    assert data["totals"]["control"] == {"PASS":1}


def test_captured_cases_do_not_gain_unobserved_demo_credit(tmp_path, monkeypatch):
    base, seal = frozen(tmp_path, monkeypatch)
    data = build(base, seal)
    assert data["demo"]["status"] == "UNVERIFIED"
    assert data["demo"]["cases"] == {}
