"""Acceptance of the host-side evidence collector. All examples are synthetic."""

import errno
import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path

import pytest

from openshell import qualify as q


BASE = Path(__file__).resolve().parents[2]
SHELL = BASE / "openshell"
CASES = "ABCDEF"


def fixtures(denied=False):
    ok = dict(uid=1000, gid=1000, mode=0o444, size=1, owner=0, error=0,
              write_error=errno.EACCES, sha256="d" * 64)
    return {f"{s}/{c}": {**ok, "sha256": None, "error": errno.EACCES}
            if denied and s == "provider" else ok.copy()
            for s in q.SOURCES for c in CASES}


def test_missing_or_inaccessible_file_never_proves_denial():
    allowed, denied = fixtures(), fixtures(True)
    q.check_probe(allowed, False, cases=CASES)
    q.check_probe(denied, True, cases=CASES)
    for change in ({"error": errno.ENOENT}, {"error": 0}, {"mode": 0o400},
                   {"sha256": "a" * 64}, {"write_error": 0}):
        row = {**denied["provider/E"], **change}
        with pytest.raises(ValueError):
            q.check_probe({**denied, "provider/E": row}, True, cases=CASES)
    with pytest.raises(ValueError):
        q.check_probe(allowed, True, cases=CASES)
    del denied["provider/C"]
    with pytest.raises(ValueError):
        q.check_probe(denied, True, cases=CASES)
    with pytest.raises(ValueError):
        q.check_probe(allowed, False)  # demo profile stays strict


def test_qa_admits_exactly_18_files_into_the_pinned_build():
    demo = (SHELL / "Dockerfile").read_text()
    image = (SHELL / "qa.Dockerfile").read_text()
    assert image == demo.replace(')" = 9', ')" = 18')
    expected = set((BASE / ".dockerignore").read_text().splitlines()[1:])
    expected.update(f"!fixtures/{s}/{c}.json" for s in q.SOURCES for c in "CDE")
    rules = (SHELL / "qa.Dockerfile.dockerignore").read_text().splitlines()
    assert rules[0] == "**" and set(rules[1:]) == expected


def test_probe_visits_all_siblings_without_touching_default(tmp_path, monkeypatch):
    from openshell import workload

    monkeypatch.setattr(workload.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(workload.os, "getegid", lambda: 1000, raising=False)
    monkeypatch.setattr(workload, "observe", lambda path: path.name)
    root = workload.tempfile.TemporaryDirectory
    monkeypatch.setattr(workload.tempfile, "TemporaryDirectory", lambda **_: root(dir=tmp_path))
    assert set(workload.probe()) == {f"{s}/{c}" for s in q.SOURCES for c in "ABF"}
    assert set(workload.probe(qa=True)) == set(fixtures())


DIGEST = "sha256:" + "d" * 64


def archive(names):
    buff = io.BytesIO()
    with tarfile.open(fileobj=buff, mode="w") as tar:
        for name in names:
            info = tarfile.TarInfo("evidence/" + name + ".json")
            info.size, info.mode = 1, 0o444
            tar.addfile(info, io.BytesIO(b"a"))
    return buff.getvalue()


@pytest.mark.parametrize("extra", [False, True])
def test_inventory_stopped_container_only(monkeypatch, extra):
    from openshell import qa

    commands = []

    def command(*args):
        commands.append(args)
        return DIGEST if args[1] == "image" else "e" * 64

    def cp(args, **kwargs):
        assert args == ["docker", "cp", "e" * 64 + ":/evidence", "-"]
        return subprocess.CompletedProcess(
            args, 0, stdout=archive(list(fixtures()) + (["provider/private"] if extra else []))
        )

    monkeypatch.setattr(q, "command", command)
    monkeypatch.setattr(subprocess, "run", cp)
    result = qa.inventory("pd:qa")
    assert result["launcher_exit"] == int(extra)
    assert result["cleanup"] and result["image_digest"] == DIGEST
    assert commands[1] == ("docker", "create", "--network=none", DIGEST)
    assert commands[-1] == ("docker", "rm", "e" * 64)
    if not extra:
        assert result["files"] == dict.fromkeys(fixtures(), hashlib.sha256(b"a").hexdigest())


def captured(payment="opaque"):
    return dict(run_id="this-run", exit_code=4, diagnostics=["unsupported_hypothesis"],
                route={"rule_id": "unexpected"},
                handler_events=[dict(tool="get_payout", status="ok", resolved_id="opaque"),
                                dict(tool="get_provider_history", status="ok")],
                safe_call_summary=[dict(tool="get_payout", queried_id="po_1042",
                                        error_code=None, refs=["L1"]),
                                   dict(tool="get_provider_history", queried_id=payment,
                                        error_code=None, refs=["P9"])])


def proof():
    return dict(uid=1000, cli=True, node=True, mcp=True, reader_denied=True,
                provider_open=True, run_id="this-run", revision="D", error=0,
                cli_pid=2, node_pid=3, mcp_pid=4)


@pytest.mark.parametrize("payment", ["opaque", "wrong"])
def test_capture_retains_nonzero_and_mismatched_answer(monkeypatch, payment):
    from openshell import qa

    output = captured(payment)
    warning = "Warning - Explanation rejected. Showing verified results only."

    def run(args, **kwargs):
        assert "PAYOUT_DETECTIVE_REVISION=D" in args and "PAYOUT_DETECTIVE_QA=1" in args
        assert args[-1] == "po_1042"
        return subprocess.CompletedProcess(args, 4, stdout="An inaccurate report.\n",
                                           stderr=warning + "\nPD_RESULT " + json.dumps(output))

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(q, "execute", lambda *args: json.dumps(proof()))
    monkeypatch.setattr(q, "check_outcome", lambda *args: pytest.fail("premature grading"))
    row = {"case": "D", "errors": []}
    qa.capture(row, "pd-check", "D")
    assert row["stdout"] == "An inaccurate report.\n"
    assert row["warnings"] == [warning] and row["result"] == output
    assert row["exit_code"] == 4 and row["containment"] == proof()
    assert bool(row["errors"]) == (payment != "opaque")


def test_no_raw_stderr_or_timeout_payload(monkeypatch):
    from openshell import qa

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(["private"], 5, output=b"SHOULD_NOT_APPEAR")

    row = {"case": "A", "errors": []}
    monkeypatch.setattr(q, "execute", lambda *args: "")
    monkeypatch.setattr(subprocess, "run", timeout)
    qa.capture(row, "pd-check", "A")
    assert row["errors"] and row["exit_code"] is None
    assert "SHOULD_NOT_APPEAR" not in json.dumps(row)
    for err in ("SHOULD_NOT_APPEAR", "PD_RESULT {bad}",
                'PD_RESULT {"turn_token":"SHOULD_NOT_APPEAR"}',
                "PD_RESULT {}\nPD_RESULT {}"):
        row = {"case": "A", "errors": []}
        proc = subprocess.CompletedProcess([], 5, stdout="", stderr=err)
        monkeypatch.setattr(subprocess, "run", lambda *args, **kw: proc)
        qa.capture(row, "pd-check", "A")
        assert row["errors"] and row["exit_code"] == 5
        assert "SHOULD_NOT_APPEAR" not in json.dumps(row)


def test_preflight_failure_is_a_record(monkeypatch):
    from openshell import qa

    def fail():
        raise RuntimeError("private host details")

    monkeypatch.setattr(q, "preflight", fail)
    run = qa.investigate("pd:qa", "C")
    assert run["case"] == "C" and run["launcher_exit"] == 1
    assert run["errors"] and run["exit_code"] is None
    assert "private host details" not in json.dumps(run)


def make_host(monkeypatch, *, cleanup_error=False):
    from openshell import qa

    calls = []
    state = {}

    def shell(*args):
        calls.append(args)
        if args[:2] == ("sandbox", "create"):
            state["name"] = args[3]
            state["policy"] = json.loads(Path(args[7]).read_text())
        if args[:2] == ("sandbox", "delete") and cleanup_error:
            raise RuntimeError("private deletion details")
        if args[:2] == ("policy", "get"):
            return json.dumps(dict(status="effective", sandbox=state["name"],
                                   policy=state["policy"], hash="sample",
                                   version=1, active_version=1))
        return "[]"

    def execute(*args):
        assert args[-1] == "--qa"
        denied = "/evidence/provider" not in state["policy"]["filesystem_policy"]["read_only"]
        return json.dumps(fixtures(denied))

    monkeypatch.setattr(q, "preflight", lambda: {"openshell": q.VERSION})
    monkeypatch.setattr(q, "command", lambda *args: DIGEST)
    monkeypatch.setattr(q, "workload", lambda name, digest: ("container", name + "-sid"))
    monkeypatch.setattr(q, "startup", lambda *args: {"abi": 4, "skipped": 0})
    monkeypatch.setattr(q, "shell", shell)
    monkeypatch.setattr(q, "execute", execute)
    monkeypatch.setattr(q, "runtime", lambda *args: None)
    monkeypatch.setattr(q, "inventory", lambda *args: [dict(name=q.MODEL_NAME, digest=q.MODEL)])
    monkeypatch.setattr(q, "blocked_reader", lambda *args: None)
    return calls


def test_three_probes_check_all_files_not_just_a(monkeypatch):
    from openshell import qa

    make_host(monkeypatch)
    series = qa.probe_series("pd:qa")
    assert not series["errors"] and len(series["runs"]) == 3
    allowed, denied, restored = series["runs"]
    assert denied["case"] == "restricted"
    assert all(r["probe_only"] and r["cleanup"] for r in series["runs"])
    assert allowed["probes_before"] == restored["probes_after"] == fixtures()
    assert denied["probes_before"] == denied["probes_after"] == fixtures(True)
    for row, key, value in ((restored, "sandbox_id", allowed["sandbox_id"]),
                            (denied, "image_digest", "changed"),
                            (denied, "effective_policy", allowed["effective_policy"])):
        with pytest.raises(ValueError):
            records = [r if r is not row else {**r, key: value} for r in series["runs"]]
            qa.check_series(records)
    denied["probes_before"]["provider/F"]["size"] += 1
    with pytest.raises(ValueError):
        qa.check_series(series["runs"])


@pytest.mark.parametrize("cleanup_error", [False, True])
def test_network_and_interruption_cleanup(monkeypatch, cleanup_error):
    from openshell import qa

    calls = make_host(monkeypatch, cleanup_error=cleanup_error)
    network = qa.investigate("pd:qa", "network")
    assert network["reader_network_denied"] and network["model_digest"] == q.MODEL
    assert network["cleanup"] != cleanup_error
    row = qa.investigate("pd:qa", "interrupt")
    assert row["launcher_exit"] == int(cleanup_error)
    assert row["cleanup"] != cleanup_error
    assert row.get("interruption_cleanup", False) != cleanup_error
    assert ("sandbox", "delete", row["name"]) in calls


@pytest.mark.parametrize("failure", ["runtime", "cleanup"])
def test_failed_sandbox_retains_probes_and_attempt(monkeypatch, failure):
    from openshell import qa

    def runtime(*args):
        raise RuntimeError("private host details")

    def observe(row, name, revision):
        row.update(result=captured(), exit_code=4, stdout="Partial output")

    make_host(monkeypatch, cleanup_error=failure == "cleanup")
    monkeypatch.setattr(qa, "capture", observe)
    if failure == "runtime":
        monkeypatch.setattr(q, "runtime", runtime)
    row = qa.investigate("pd:qa", "E")
    assert row["launcher_exit"] == 1 and row["errors"] and row["revision"] == "E"
    assert row["probes_before"] == row["probes_after"] == fixtures()
    assert "private" not in json.dumps(row)
    if failure == "runtime":
        assert row["cleanup"] and row["exit_code"] is None
    else:
        assert not row["cleanup"] and row["exit_code"] == 4 and row["result"] == captured()
