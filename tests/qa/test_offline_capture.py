from pathlib import Path

import pytest

from tests.qa import campaign as c
from tests.qa.offline_capture import matrix, execute, add_package, cases


def test_small_matrix_and_torn_start(tmp_path):
    examples = matrix()
    assert list(examples)[:6] == list("ABCDEF")
    assert {"H1","H2","reverse-A","commit-delay","commit-failure"} <= examples.keys()
    example = examples["A"]
    with pytest.raises(ValueError):
        add_package(examples, {"A":example[1]}, None, "A")
    counter = []

    def capture(name, path, fixtures):
        counter.append(name)
        if name == "A":
            raise RuntimeError("synthetic private text")
        assert path.parent.exists()
        return {"result": None, "exit": 3, "cleanup": True, "child_stopped": True}

    root = tmp_path / "qa"
    jobs = {}
    add_package(jobs, {"A":["S01-01"], "B":["S01-01"]}, capture, None)
    c.prepare(root, {}, jobs.keys())
    execute(root, jobs, tmp_path)
    assert counter == ["A", "B"]
    assert "private text" not in (root / 'attempts/A.001.json').read_text()
    assert c.read(root / 'attempts/B.001.json')["status"] == "CAPTURED"
    assert c.read(root / 'attempts/A.001.json')["status"] == "BLOCKED"
    execute(root, jobs, tmp_path)
    assert len(counter) == 2
    manifest = c.verify(root, c.seal(root))
    assert manifest["coverage"]["S01-01"] == ["A.001","B.001"]


def test_stop_on_boundary(tmp_path):
    def capture(name, path, fixtures):
        return {"cleanup":False}
    jobs = {}
    add_package(jobs, {"A":["S01-01"], "B":["S01-01"]}, capture, None)
    root = tmp_path / "records"
    c.prepare(root, {}, jobs.keys())
    with pytest.raises(RuntimeError):
        execute(root, jobs, tmp_path)
    assert not (root / "starts/B.001.json").exists()


def test_blind_capture_preserves_omission(tmp_path):
    fixtures = Path(__file__).resolve().parents[2] / "fixtures"
    row = cases("omit-provider", tmp_path, fixtures)
    assert len(row["wire"]) == 2
    assert row["counts"]["explain"] == 0 and row["result"]["assessment"] is None
    assert row["child_stopped"] and row["cleanup"]
