from zipfile import ZipFile

import pytest

from tests.qa import audit, campaign, handoff


def sample(tmp_path):
    base = tmp_path / "campaign"
    for stream in ("offline", "live"):
        root = base / stream
        campaign.prepare(root, {}, ["test"])
        uid = campaign.begin(root, "test", "Example", stream, ["S01-05"])
        campaign.end(root, uid, {"exit": 0})
    campaign.save(base / "coverage.json", {"attempts": [], "requests": 0})
    fingerprint = audit.freeze(base, ["coverage.json"])
    (base / "private.log").write_text("private log")
    return base, fingerprint


def test_only_verified_members_leave_folder(tmp_path):
    base, fp = sample(tmp_path)
    output = tmp_path / "copy.zip"
    handoff.pack(base, fp, output)
    with ZipFile(output) as bundle:
        assert "private.log" not in bundle.namelist()
        assert "coverage.json" in bundle.namelist()
        assert "offline/attempts/test.001.json" in bundle.namelist()
        assert "live/manifest.json" in bundle.namelist()
        assert bundle.testzip() is None
    with pytest.raises(FileExistsError):
        handoff.pack(base, fp, output)
    (base / "coverage.json").write_text("{}")
    with pytest.raises(ValueError):
        handoff.pack(base, fp, tmp_path / "second.zip")
    assert not (tmp_path / "second.zip").exists()


def test_blind_summary_does_not_invent_a_grade():
    info = {"live":{"planned":1,"attempts":1,"controls":3}, "requests":5,
            "blocked":[], "offline":{"planned":1,"attempts":1,"states":{"CAPTURED":1}},
            "missing_assignments":[], "clock_issues":[], "request_gaps":{}, "recorder_errors":0,
            "attempts":[{"id":"r1-A","requests":5,"seconds":1.75,"start":"cold",
                         "cleanup":True,"flags":[]}]}
    results = {"checks":{"OS-01":"PASS"},"rotation":{},"issues":[],
               "capture_integrity":"PASS","repeat_agreement":{"A":True,"B":False},
               "restored_A_agreement":None,"rotated_agreement":True}
    summary = handoff.markdown(info, results, "e"*64)
    assert "UNVERIFIED" in summary and "r1-A" in summary and "1.750" in summary
    assert "e"*64 in summary and "OS-01" in summary and "B | Different" in summary
    assert "None" not in summary
