import json
from zipfile import ZipFile

import pytest

from tests.qa import qa1, grader


def test_independent_key_mapping_no_other_archive_members(tmp_path):
    data = {
        "schema_version": "qa-1",
        "common": {},
        "cases": [
            {"case": "X", "cutoff": "2027-01-01T00:00:00Z", "expected": {"gathering": "new"}}
        ],
    }
    path = tmp_path / "fiction.zip"
    with ZipFile(path, "w") as z:
        z.writestr("qa/Expected-Results.json", json.dumps(data))
        z.writestr("qa/instructions.md", "this is not a data source")
    key, h = qa1.load_key(path)
    assert key == data and len(h) == 64
    data["cases"].append(data["cases"][0])
    file = tmp_path / "duplicate.json"
    file.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        qa1.load_key(file)


def test_ordered_lists_unordered_refs_and_omitted_reason():
    expected = {
        "assessment": {
            "findings": {"sample": {"value": "new", "refs": ["M1", "M2"], "rule_id": "T7"}},
            "dated_record_refs_in_order": ["M1", "M2"],
        },
        "route": {"disposition": "open", "checks": [{"id": "first"}, {"id": "second"}]},
    }
    got = {
        "result": {
            "assessment": {
                "findings": [
                    {
                        "id": "sample",
                        "value": "new",
                        "refs": ["M2", "M1"],
                        "rule_id": "T7",
                        "reason_code": "separate",
                    }
                ],
                "timeline": [{"ref": "M1"}, {"ref": "M2"}],
            },
            "route": {"disposition": "keep_open", "checks": [{"id": "first"}, {"id": "second"}]},
        }
    }

    def status():
        return {r["check"]: r["status"] for r in grader.compare(*qa1.structured(expected, got))}

    r = status()
    assert r["assessment.findings.sample.refs[0]"] == "PASS"
    assert r["assessment.findings.sample.reason_code"] == "UNVERIFIED"
    assert r["route.disposition"] == "PASS"
    got["result"]["assessment"]["timeline"].reverse()
    got["result"]["route"]["checks"].reverse()
    r = status()
    assert r["assessment.dated_record_refs_in_order[0]"] == "FAIL"
    assert r["route.checks[0].id"] == "FAIL"


def test_mutation_and_restoration_boundary():
    assert qa1.classify({"case": "G", "slot": "g-owner"}) == "G"
    assert qa1.classify({"case": "G", "slot": "g-emphasis"}) == "A"
    for case, slot in [
        ("G", "g-early"),
        ("G", "g-empty-valid"),
        ("denied", "restricted-A"),
        ("A", "omit-provider"),
        ("restored", "restored-A"),
    ]:
        assert qa1.classify({"case": case, "slot": slot}) is None


def test_null_absence_and_preservation():
    expected = {"assessment": None}
    got = {"result": {"assessment": None}}
    assert grader.compare(*qa1.structured(expected, got))[0]["status"] == "PASS"
    del got["result"]["assessment"]
    assert grader.compare(*qa1.structured(expected, got))[0]["status"] == "UNVERIFIED"
    data = {"result": {"explanation": {"hypothesis": "invented"}}}
    scores = grader.compare(*qa1.structured({"allowed_hypotheses": ["none", "tentative"]}, data))
    assert grader.verdict(scores) == "FAIL"
    data.update(before_explanation={"assessment": "x"}, after_explanation={"assessment": "y"})
    scores = grader.compare(*qa1.structured({"preserve_assessment_from": "X"}, data))
    assert grader.verdict(scores) == "FAIL"
