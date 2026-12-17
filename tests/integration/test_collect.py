"""Exercise collection logic with isolated inputs. No qualification files emitted."""

import io
import tarfile
from copy import deepcopy

import pytest


def test_digest_snapshot_stopped_container(monkeypatch):
    from . import collect

    invocations = []

    def docker(*args):
        invocations.append(args)
        if args[0] == "image":
            return b"sha256:" + b"a" * 64
        if args[0] == "create":
            return b"b" * 64
        if args[0] == "cp":
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as archive:
                item = tarfile.TarInfo(args[1].split("/")[-1])
                item.size = 3
                archive.addfile(item, io.BytesIO(b"abc"))
            return stream.getvalue()
        assert args[0] == "rm"

    monkeypatch.setattr(collect, "docker", docker)
    snap = collect.snapshot("pd:live")
    assert len(snap["fixtures"]) == 9
    assert set(snap["fixtures"].values()) == {
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    }
    assert invocations[1][-1] == snap["image_digest"]
    assert invocations[-1] == ("rm", "b" * 64)


def test_denied_cli_uses_real_recorder_window():
    from .collect import bind_capture

    run = dict(case="denied", probe_only=False, sandbox_id="opaque", model_digest="a"*64,
               started="2026-12-16T09:00:00Z", finished="2026-12-16T09:01:00Z")
    row = dict(model="measured", digest="a" * 64, at="2026-12-16T09:00:01Z")
    inventory = [dict(row, at="2026-12-16T08:59:59Z"), row]
    entry = bind_capture(run, inventory)
    assert entry["case"] == "restricted" and entry["capture"] == [row]
    assert entry["model"] == row["model"] and entry["model_digest"] == row["digest"]
    with pytest.raises(AssertionError):
        bind_capture(dict(run, probe_only=True), inventory)
    with pytest.raises(AssertionError):
        bind_capture(run, inventory[:1])


@pytest.mark.parametrize("damage", ["read", "write", "host", "post", "missing", "changed", "spoofed"])
def test_restricted_provider_hash_must_be_external(damage):
    from .collect import check_probes
    from .transport import hashes

    hashes_by_file = {f"{name}/{case}": value for case in "ABF" for name, value in hashes(case).items()}
    rows = {
        key: dict(uid=1000, gid=1000, owner=0, mode=0o444, size=123, write_error=13,
                  error=13 if key.startswith("provider/") else 0,
                  sha256=None if key.startswith("provider/") else value)
        for key, value in hashes_by_file.items()
    }
    run = dict(case="restricted", image_digest="sha256:" + "f"*64, probe=rows["provider/A"],
               fixture_before={key: rows[key + "/A"]["sha256"] for key in ("internal", "ingress", "provider")},
               probes_before=rows, probes_after=deepcopy(rows))
    run["fixture_after"] = run["fixture_before"].copy()
    before = dict(image_digest=run["image_digest"], fixtures=hashes_by_file)
    after = deepcopy(before)
    original = deepcopy(run)
    check_probes(run, before, after)
    assert run == original
    if damage == "host":
        before["image_digest"] = "sha256:" + "a"*64
    if damage == "post":
        after["fixtures"]["provider/A"] = None
    if damage == "missing":
        del rows["internal/F"]
    if damage == "changed":
        run["probes_after"]["ingress/A"]["sha256"] = "e" * 64
    if damage == "spoofed":
        run["fixture_before"]["provider"] = hashes_by_file["provider/A"]
    if damage == "read":
        rows["provider/A"].update(error=0, sha256=hashes_by_file["provider/A"])
        run["probes_after"] = deepcopy(rows)
    if damage == "write":
        rows["ingress/B"]["write_error"] = 0
        run["probes_after"] = deepcopy(rows)
    with pytest.raises(AssertionError):
        check_probes(run, before, after)


@pytest.mark.parametrize("field,value", [
    ("cli_pid", 0), ("node_pid", 5), ("mcp_pid", False), ("run_id", "stale"),
    ("error", 0), ("revision", "B"), ("provider_open", False),
])
def test_active_guard_identifies_this_sandbox_and_denied_open(field, value):
    from .collect import process_map

    guard = dict(cli=True, node=True, mcp=True, reader_denied=True, provider_open=True, uid=1000,
                 cli_pid=3, node_pid=4, mcp_pid=5, run_id="fresh", revision="A", error=13)
    entry = dict(case="restricted", sandbox_id="actual", result={"run_id": "fresh"}, containment=guard)
    assert process_map(entry) == {
        "cli": {"sandbox_id": "actual", "pid": 3},
        "node": {"sandbox_id": "actual", "pid": 4},
        "mcp": {"sandbox_id": "actual", "pid": 5},
    }
    guard[field] = value
    with pytest.raises(AssertionError):
        process_map(entry)


def test_recorder_cannot_replace_launcher_model_pin():
    from .collect import bind_capture

    launcher = dict(case="A", probe_only=False, model_digest="b"*64,
                    started="2026-12-16T09:00:00Z", finished="2026-12-16T09:01:00Z")
    row = dict(model="observed", digest="a"*64, at="2026-12-16T09:00:01Z")
    with pytest.raises(AssertionError):
        bind_capture(launcher, [row])


@pytest.mark.parametrize("fault", ["fallback", "no_network_denial", "bad_image", "killed", "offline_missing"])
def test_native_negative_controls(fault):
    from .collect import check_controls

    run = dict(image_digest="sha256:" + "a"*64, effective_policy={"version": 1},
               model_digest="b"*64, sandbox_id="case")
    controls = {
        "network": dict(run, case="network", sandbox_id="net", cleanup=True, probe_only=False,
                        reader_network_denied=True),
        "offline": dict(run, case="offline", sandbox_id="off", cleanup=True, probe_only=False,
                        exit_code=3, diagnostics=["runtime_failed"],
                        endpoint_off=dict(failed=True, fallback=False, provider_outage=False)),
        "interrupt": dict(interruption_cleanup=True, name="pd-123456781234"),
    }
    check_controls(controls, run)
    if fault == "fallback":
        controls["offline"]["endpoint_off"]["fallback"] = True
    if fault == "no_network_denial":
        controls["network"]["reader_network_denied"] = False
    if fault == "bad_image":
        controls["network"]["image_digest"] = "old"
    if fault == "killed":
        controls["interrupt"]["interruption_cleanup"] = False
    if fault == "offline_missing":
        controls["offline"]["diagnostics"] = []
    with pytest.raises(AssertionError):
        check_controls(controls, run)


@pytest.mark.parametrize("loaded", [False, True])
def test_model_state_is_observed_and_local_only(loaded):
    from .collect import daemon_state

    model = {"name": "model", "digest": "a"*64}
    responses = {
        "/api/tags": {"models": [model]},
        "/api/status": {"cloud": {"disabled": True}},
        "/api/version": {"version": "measured"},
        "/api/ps": {"models": [model] if loaded else []},
    }
    observed = daemon_state(responses.__getitem__)
    assert observed["ollama"] == "measured" and observed["cloud_disabled"] is True
    assert observed["start_kind"] == ("warm" if loaded else "cold")
    assert observed["model_digest"] == model["digest"]
    responses["/api/status"]["cloud"]["disabled"] = False
    with pytest.raises(AssertionError):
        daemon_state(responses.__getitem__)
