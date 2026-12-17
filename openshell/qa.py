"""Host-only, blind OpenShell capture for the six-case QA build.

A launcher return code describes collection only. The application exit and
its sanitized outputs are observations, even when the application fails.
"""

import argparse
import hashlib
import io
import json
import re
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import uuid
from pathlib import Path

if __package__:
    from . import qualify as q
else:
    import qualify as q


CASES = "ABCDEF"
FILES = {f"{s}/{c}" for s in q.SOURCES for c in CASES}
WARNINGS = {
    "Warning - Explanation rejected. Showing verified results only.",
    "Warning - Explanation failed. Showing verified results only.",
    "Warning - Workspace cleanup failed.",
    "Warning - Investigation ended with a run error.",
    "Investigation could not finish. No financial verdict.",
    "Report output failed.",
}
PRIVATE = re.compile(
    r"(?i)(turn_token|model_text|trace_dir|raw_output|api_key|/sandbox/|/tmp/|"
    r"/home/|[a-z]:\\|mutation_sentinel|-----BEGIN .*PRIVATE KEY-----)"
)


def image_id(image):
    digest = q.command("docker", "image", "inspect", "--format", "{{.Id}}", image)
    if not re.fullmatch("sha256:[0-9a-f]{64}", digest):
        raise ValueError("image ID")
    return digest


def finish(row):
    row["launcher_exit"] = int(bool(row["errors"]))
    row["at"] = q.timestamp()
    return row


def hashes(payload):
    """Hash the archive in memory. Never extract a path or interpret source data."""
    files = {}
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
        for member in archive:
            if member.isdir():
                continue
            key = member.name.removeprefix("evidence/").removesuffix(".json")
            if (key not in FILES or key in files or not member.isfile()
                    or member.name != f"evidence/{key}.json" or member.size <= 0):
                raise ValueError("unexpected evidence file")
            with archive.extractfile(member) as stream:
                files[key] = hashlib.sha256(stream.read()).hexdigest()
    if files.keys() != FILES:
        raise ValueError("incomplete evidence inventory")
    return files


def inventory(image):
    row = {"errors": [], "cleanup": None}
    try:
        digest = row["image_digest"] = image_id(image)
        container = q.command("docker", "create", "--network=none", digest)
        if not re.fullmatch("[0-9a-f]{64}", container):
            raise ValueError("container ID")
        row["cleanup"] = False
        try:
            payload = subprocess.run(
                ["docker", "cp", f"{container}:/evidence", "-"], check=True,
                stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
            ).stdout
            row["fixtures"] = row["files"] = hashes(payload)
        finally:
            q.command("docker", "rm", container)
            row["cleanup"] = True
    except (Exception, KeyboardInterrupt) as exc:
        row["errors"].append("inventory:" + type(exc).__name__)
    return finish(row)


def unique(pairs):
    data = {}
    for key, value in pairs:
        if key in data or key in {"raw", "prompt", "token", "messages", "manifest",
                                  "workspace", "stderr", "arguments_json"}:
            raise ValueError("duplicate or private field")
        data[key] = value
    return data


def project(raw):
    data = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(data, dict) or PRIVATE.search(json.dumps(data)):
        raise ValueError("unsafe field")
    return data


def check_reader(result, proof, revision, denied):
    """Bind the physical open to a committed mapping without checking any verdict."""
    q.check_containment(proof)
    q.check_open(proof, result["run_id"], revision, denied)
    calls = result["safe_call_summary"]
    events = result["handler_events"]
    first = calls[0]
    mapping = events[0].get("resolved_id")
    if (not mapping or first["tool"] != "get_payout" or first["queried_id"] != "po_1042"
            or "L1" not in first["refs"] or first["error_code"] or events[0]["status"] != "ok"
            or [e["tool"] for e in events] != [c["tool"] for c in calls]):
        raise ValueError("no committed mapping")
    provider, = [c for c in calls if c["tool"] == "get_provider_history"]
    if any(c["queried_id"] != mapping for c in calls[1:]):
        raise ValueError("wrong downstream ID")
    if denied and (provider["error_code"] != "EACCES" or provider["refs"]):
        raise ValueError("denied open not corroborated")


def read_cli(row, proc):
    row["exit_code"] = proc.returncode
    if PRIVATE.search(proc.stdout):
        row["errors"].append("private_stdout")
    else:
        row["stdout"] = proc.stdout
    lines = proc.stderr.splitlines()
    row["warnings"] = [s for s in lines if s in WARNINGS]
    results = [s[10:] for s in lines if s.startswith("PD_RESULT ")]
    row["unrecognized_stderr_count"] = len(lines) - len(results) - len(row["warnings"])
    if len(results) != 1:
        row["errors"].append("missing_or_duplicate_result")
        return
    result = row["result"] = project(results[0])
    row["diagnostics"] = result.get("diagnostics", [])
    if result.get("exit_code") != proc.returncode:
        row["errors"].append("cli_exit_mismatch")


def capture(row, name, revision):
    row["exit_code"] = None
    q.execute(name, "/usr/bin/test", "!", "-e", "/sandbox/.reader-proof")
    args = q.cli_args(name, revision, qa=True)
    row["started"] = q.timestamp()
    try:
        proc = subprocess.run(args, timeout=420, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        read_cli(row, proc)
    except (ValueError, subprocess.SubprocessError, OSError) as exc:
        row["errors"].append("cli:" + type(exc).__name__)
    finally:
        row["finished"] = q.timestamp()
    if row["case"] == "offline":
        return
    try:
        proof = project(q.execute(name, "/bin/cat", "/sandbox/.reader-proof"))
        row["containment"] = proof
        check_reader(row["result"], proof, revision, row["case"] == "restricted")
    except Exception as exc:
        row["errors"].append("reader_proof:" + type(exc).__name__)


def probes(row, name, revision, denied, stage):
    records = project(q.execute(name, "/usr/local/bin/python", "/app/workload.py", "--qa"))
    row[f"probes_{stage}"] = records
    q.check_probe(records, denied, cases=CASES)
    row[f"fixture_{stage}"] = {s: records[f"{s}/{revision}"]["sha256"] for s in q.SOURCES}
    if stage == "before":
        row["probe"] = records[f"provider/{revision}"]
    elif records != row["probes_before"]:
        raise ValueError("fixture change")


def verify_policy(name, expected):
    response = json.loads(q.shell("policy", "get", name, "--full", "-o", "json"))
    if (response["status"] != "effective" or response["sandbox"] != name
            or response["active_version"] != response["version"]):
        raise ValueError("policy not effective")
    q.check_effective(response["policy"], expected)
    return response["hash"]


def exercise(row, container, revision, denied):
    name = row["name"]
    expected = q.policy(denied)
    row["stage"] = "policy"
    row["policy_hash"] = verify_policy(name, expected)
    row["effective_policy"] = expected
    row["landlock"] = q.startup(container, expected)
    row["stage"] = "before"
    probes(row, name, revision, denied, "before")
    try:
        row["stage"] = "runtime"
        row["started"] = q.timestamp()
        if not row["probe_only"]:
            q.runtime(name, row["versions"])
            row["stage"] = "network"
            if row["case"] == "offline":
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1", 11434)) == 0 or q.inventory(name):
                        raise ValueError("test endpoint still on")
                row["endpoint_unreachable"] = True
            else:
                row["model_digest"] = q.check_model(q.inventory(name), q.MODEL_NAME, q.MODEL)
                row["model"] = q.MODEL_NAME
                q.blocked_reader(name)
                row["reader_network_denied"] = True
            if row["case"] != "network":
                row["stage"] = "cli"
                capture(row, name, revision)
    finally:
        row.setdefault("finished", q.timestamp())
        try:
            probes(row, name, revision, denied, "after")
            row["landlock"] = q.startup(container, expected)
            if row["policy_hash"] != verify_policy(name, expected):
                raise ValueError("policy changed")
        except Exception as exc:
            row["errors"].append("after:" + type(exc).__name__)


def investigate(image, case, probe_only=False):
    name = "pd-" + uuid.uuid4().hex[:12]
    denied = case == "denied"
    revision = case if case in CASES else "A"
    row = dict(case="restricted" if denied else case, name=name, revision=revision,
               probe_only=probe_only, stage="preflight", errors=[], cleanup=None, exit_code=None)
    try:
        row["versions"] = q.preflight()
        digest = row["image_digest"] = image_id(image)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.yaml"
            path.write_text(json.dumps(q.policy(denied)))
            row["stage"] = "create"
            row["cleanup"] = False
            with q.disposable(q.shell, name, image, str(path)):
                try:
                    row["stage"] = "workload"
                    container, row["sandbox_id"] = q.workload(name, digest)
                    if case == "interrupt":
                        row["stage"] = "interrupt"
                        signal.raise_signal(signal.SIGINT)
                    exercise(row, container, revision, denied)
                except KeyboardInterrupt:
                    if case != "interrupt":
                        row["errors"].append("interrupted")
                except Exception as exc:
                    row["errors"].append(row["stage"] + ":" + type(exc).__name__)
                row["stage"] = "cleanup"
            row["cleanup"] = True
            if case == "interrupt":
                row["interruption_cleanup"] = not row["errors"]
            row["stage"] = "finished"
    except (Exception, KeyboardInterrupt) as exc:
        row["errors"].append(row["stage"] + ":" + type(exc).__name__)
    return finish(row)


def check_series(runs):
    allowed, restricted, restored = runs
    if (len({r["sandbox_id"] for r in runs}) != 3
            or len({r["image_digest"] for r in runs}) != 1
            or any(r["errors"] or not r["cleanup"] for r in runs)
            or any(r["probes_before"] != r["probes_after"] for r in runs)
            or restored["probes_before"] != allowed["probes_before"]):
        raise ValueError("missing replay, changed image or fixture")
    for record, denied in zip(runs, (False, True, False), strict=True):
        q.check_effective(record["effective_policy"], q.policy(denied))
        q.check_probe(record["probes_before"], denied, cases=CASES)
    for key, normal in allowed["probes_before"].items():
        reduced = restricted["probes_before"][key]
        if key.startswith("provider/"):
            q.check_pair(normal, reduced)
        elif normal != reduced:
            raise ValueError("unrelated fixture changed")


def probe_series(image):
    row = {"errors": [], "runs": []}
    for case in ("A", "denied", "restored"):
        run = investigate(image, case, probe_only=True)
        row["runs"].append(run)
        if run["errors"]:
            row["errors"].append("probe:" + case)
            return finish(row)
    try:
        check_series(row["runs"])
    except (ValueError, TypeError, KeyError):
        row["errors"].append("inconsistent_probe_series")
    return finish(row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--inventory", action="store_true")
    group.add_argument("--probe-series", action="store_true")
    group.add_argument("--case", choices=(*CASES, "denied", "restored"))
    group.add_argument("--control", choices=("network", "offline", "interrupt"))
    args = parser.parse_args()
    if args.inventory:
        row = inventory(args.image)
    elif args.probe_series:
        row = probe_series(args.image)
    else:
        row = investigate(args.image, args.case or args.control)
    print(json.dumps(row, sort_keys=True))
    return row["launcher_exit"]


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
