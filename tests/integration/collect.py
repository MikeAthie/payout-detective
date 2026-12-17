"""Join sanitized launcher and recorder output on the host, never in the image."""

import argparse
import hashlib
import http.client
import io
import json
import re
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path

SOURCES = ("internal", "provider", "ingress")
ORDER = ("A", "F", "B", "denied", "restored")


def docker(*args):
    return subprocess.run(
        ["docker", *args], capture_output=True, check=True, timeout=60, stdin=subprocess.DEVNULL,
    ).stdout


def snapshot(image):
    """Hash the immutable build using a disposable stopped container. No execution."""
    digest = docker("image", "inspect", "--format", "{{.Id}}", image).decode().strip()
    assert re.fullmatch("sha256:[0-9a-f]{64}", digest)
    container = docker("create", "--network=none", digest).decode().strip()
    assert re.fullmatch("[0-9a-f]{64}", container)
    fixtures = {}
    try:
        for source in SOURCES:
            for case in "ABF":
                key = f"{source}/{case}"
                payload = docker("cp", f"{container}:/evidence/{key}.json", "-")
                with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
                    member, = archive.getmembers()
                    assert member.isfile() and member.name == f"{case}.json"
                    with archive.extractfile(member) as stream:
                        fixtures[key] = hashlib.file_digest(stream, "sha256").hexdigest()
    finally:
        docker("rm", container)
    return {"image_digest": digest, "fixtures": fixtures, "at": datetime.now(timezone.utc).isoformat()}


def daemon_state(get):
    """Record model residency before a run without invoking inference."""
    model, = get("/api/tags")["models"]
    disabled = get("/api/status")["cloud"]["disabled"]
    assert disabled is True
    version = get("/api/version")["version"]
    loaded = [item["digest"] for item in get("/api/ps")["models"]]
    return {
        "at": datetime.now(timezone.utc).isoformat(), "ollama": version,
        "cloud_disabled": disabled, "model": model["name"], "model_digest": model["digest"],
        "start_kind": "warm" if model["digest"] in loaded else "cold",
    }


def local_metadata(port, path):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        assert response.status == 200
        return json.load(response)
    finally:
        connection.close()


def bind_capture(run, inventory):
    assert run["probe_only"] is False
    start, finish = map(datetime.fromisoformat, (run["started"], run["finished"]))
    assert start.tzinfo and finish.tzinfo and start < finish
    rows = [row for row in inventory if start <= datetime.fromisoformat(row["at"]) <= finish]
    assert rows, "no recorder requests during CLI window"
    assert run["model_digest"].removeprefix("sha256:") == rows[0]["digest"]
    if "model" in run:
        assert run["model"] == rows[0]["model"]
    return {
        **run, "case": "restricted" if run["case"] == "denied" else run["case"],
        "capture": rows, "model": rows[0]["model"],
    }


def process_map(entry):
    """Join the workload's monitored S04 open to the launcher sandbox label."""
    from .live import check_containment

    guard = entry["containment"]
    check_containment(guard, 1000)
    name = entry["case"]
    assert guard["run_id"] == entry["result"]["run_id"]
    assert guard["revision"] == ("A" if name in ("restricted", "restored") else name)
    assert guard["error"] == (13 if name == "restricted" else 0)
    pids = {role: guard[f"{role}_pid"] for role in ("cli", "node", "mcp")}
    assert all(type(pid) is int and pid > 0 for pid in pids.values())
    assert len(set(pids.values())) == 3
    return {
        role: {"sandbox_id": entry["sandbox_id"], "pid": pid}
        for role, pid in pids.items()
    }


def check_probes(run, before, after):
    """Null stays null for denied reads. Compare the image separately."""
    from .transport import hashes

    assert run["image_digest"] == before["image_digest"] == after["image_digest"]
    expected = {f"{s}/{c}": h for c in "ABF" for s, h in hashes(c).items()}
    assert before["fixtures"] == after["fixtures"] == expected
    rows = run["probes_before"]
    assert rows == run["probes_after"] and set(rows) == set(expected)
    restricted = run["case"] == "restricted"
    revision = "A" if run["case"] in ("restricted", "restored", "network", "offline") else run["case"]
    assert run["probe"] == rows[f"provider/{revision}"]
    selected = {s: rows[f"{s}/{revision}"]["sha256"] for s in SOURCES}
    assert run["fixture_before"] == run["fixture_after"] == selected
    for key, row in rows.items():
        assert (row["uid"], row["gid"], row["owner"], row["mode"]) == (1000, 1000, 0, 0o444)
        assert row["size"] > 0 and row["write_error"] == 13
        if restricted and key.startswith("provider/"):
            assert row["error"] == 13 and row["sha256"] is None
        else:
            assert row["error"] == 0 and row["sha256"] == expected[key]


def check_controls(controls, baseline):
    network, offline = controls["network"], controls["offline"]
    assert network["reader_network_denied"] is True
    assert network["model_digest"] == baseline["model_digest"]
    assert len({baseline["sandbox_id"], network["sandbox_id"], offline["sandbox_id"]}) == 3
    for name in ("network", "offline"):
        observed = controls[name]
        assert observed["case"] == name and observed["probe_only"] is False
        assert observed["image_digest"] == baseline["image_digest"]
        assert observed["effective_policy"] == baseline["effective_policy"]
        assert observed["cleanup"] is True
    assert offline["exit_code"] == 3 and offline["diagnostics"]
    assert offline["endpoint_off"] == {"failed": True, "fallback": False, "provider_outage": False}
    assert controls["interrupt"]["interruption_cleanup"] is True
    assert re.fullmatch("pd-[0-9a-f]{12}", controls["interrupt"]["name"])


def assemble(root, inventory_path):
    from .live import parse_bundle, review

    def read(name):
        return parse_bundle((root / f"{name}.json").read_text(encoding="utf-8-sig"))

    inventory = [parse_bundle(line) for line in inventory_path.read_text(
        encoding="utf-8-sig").splitlines() if line.strip()]
    before, after = read("image_before"), read("image_after")
    runs = []
    for name in ORDER:
        raw = read(name)
        assert raw["case"] in (("denied", "restricted") if name == "denied" else (name,))
        entry = bind_capture(raw, inventory)
        entry["processes"] = process_map(entry)
        state = read("state_" + name)
        entry["daemon"] = state
        entry["start_kind"] = state["start_kind"]
        entry["versions"] = {**raw["versions"], "ollama": state["ollama"]}
        runs.append(entry)

    bundle = {
        "kind": "openshell-openclaw", "runs": runs,
        "controls": {name: read(name) for name in ("network", "offline", "interrupt")},
        "image_before": before, "image_after": after,
    }
    review(bundle)
    return bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path)
    parser.add_argument("--inventory", type=Path, help="S02 recorder JSON Lines, filtered by launcher times")
    parser.add_argument("--snapshot", metavar="IMAGE", help="print one host-only image inventory")
    parser.add_argument("--daemon-state", type=int, choices=(21434, 21435),
                        help="read the S02 loopback daemon's metadata before a case")
    args = parser.parse_args()
    if not __debug__:
        parser.error("verification requires Python assertions")
    try:
        if args.daemon_state:
            print(json.dumps(daemon_state(lambda path: local_metadata(args.daemon_state, path))))
            return
        if args.snapshot:
            print(json.dumps(snapshot(args.snapshot), sort_keys=True))
            return
        if not args.root:
            parser.error("provide a directory of real launcher records")
        bundle = assemble(args.root, args.inventory or args.root / "inventory.jsonl")
        with (args.root / "qualification.json").open("x", encoding="utf-8") as output:
            json.dump(bundle, output, indent=2)
    except (AssertionError, OSError, ValueError, KeyError, TypeError, IndexError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        frame = error.__traceback__
        while frame.tb_next:
            frame = frame.tb_next
        parser.error(f"unverified collection ({type(error).__name__} in "
                     f"{frame.tb_frame.f_code.co_name}, line {frame.tb_lineno})")
    print("Five sanitized runs checked. Review launcher provenance before claiming live qualification.")


if __name__ == "__main__":
    main()
