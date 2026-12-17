"""Host-side OpenShell qualification. Never ships in the workload."""

import argparse
import contextlib
import ctypes
import errno
import json
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


def check_pair(allowed, restricted):
    """Deny the same existing, world-readable file as the same non-root identity."""
    if allowed["error"] != 0 or not re.fullmatch("[0-9a-f]{64}", allowed["sha256"] or ""):
        raise ValueError("missing successful control")
    if restricted["error"] != errno.EACCES or restricted["sha256"] is not None:
        raise ValueError("expected EACCES and no provider payload")
    if (allowed["uid"] <= 0 or allowed["gid"] <= 0 or allowed["mode"] != 0o444
            or allowed["size"] <= 0 or allowed["owner"] != 0):
        raise ValueError("ordinary permissions or invalid file")
    for field in ("uid", "gid", "size", "mode", "owner"):
        if restricted[field] != allowed[field]:
            raise ValueError(f"changed {field}")


def policy(denied):
    result = json.loads(Path(__file__).with_name("policy.yaml").read_text())
    if denied:
        result["filesystem_policy"]["read_only"].remove("/evidence/provider")
    return result


def check_effective(actual, expected):
    fs = actual["filesystem_policy"]
    allowed = {"/usr", "/etc", "/proc", "/lib", "/app", "/tmp", "/var/log", "/dev/urandom",
               "/evidence/internal", "/evidence/ingress", "/evidence/provider"}
    if (actual != expected or not set(fs["read_only"]) <= allowed
            or fs["read_write"] != ["/sandbox", "/dev/null"] or fs["include_workdir"]
            or actual["landlock"]["compatibility"] != "hard_requirement"):
        raise ValueError("unexpected effective policy")


def check_logs(logs, expected):
    fs = expected["filesystem_policy"]
    ro, rw = len(fs["read_only"]), len(fs["read_write"])
    if "Skipping" in logs or "BestEffort" in logs:
        raise ValueError("degraded Landlock")
    # The pinned Docker driver grants three additional runtime CA paths.
    available = re.findall(
        r"Landlock filesystem sandbox available \[abi:[vV](\d+) compat:HardRequirement "
        rf"ro:{ro} rw:{rw}\]", logs,
    )
    if not available or min(map(int, available)) < 3:
        raise ValueError("missing kernel ABI or requested paths")
    ro += 3
    versions = re.findall(
        r"Applying Landlock filesystem sandbox \[abi:[vV](\d+) compat:HardRequirement "
        rf"ro:{ro} rw:{rw}\]", logs,
    )
    applied = re.findall(r"Landlock ruleset built \[rules_applied:(\d+) skipped:(\d+)\]", logs)
    if (not versions or min(map(int, versions)) < 3 or len(versions) != len(applied)
            or set(applied) != {(str(ro + rw), "0")}):
        raise ValueError("missing or incomplete strict workload startup")
    return {"abi": int(available[0]), "applied": ro + rw, "skipped": 0}


@contextlib.contextmanager
def disposable(run, name, image, path):
    try:
        run("sandbox", "create", "--name", name, "--from", image, "--policy", path,
            "--no-auto-providers", "--no-tty", "--detach", "--", "/bin/sleep", "infinity")
        yield
    finally:
        run("sandbox", "delete", name)
        for _ in range(60):
            listing = json.loads(run("sandbox", "list", "-o", "json"))
            if name not in json.dumps(listing):
                break
            time.sleep(0.5)
        else:
            raise ValueError("sandbox cleanup not confirmed")


def check_outcome(case, data, code):
    denied = case == "denied"
    calls = data["safe_call_summary"]
    if len(calls) < 2 or code != data["exit_code"] or code != (3 if denied else 0):
        raise ValueError("unexpected calls or exit")
    first = calls[0]
    if (first["tool"] != "get_payout" or first["queried_id"] != "po_1042"
            or "L1" not in first["refs"] or first["error_code"]):
        raise ValueError("missing committed mapping")
    history = [c for c in calls if c["tool"] == "get_provider_history"]
    if len(history) != 1 or not history[0]["queried_id"]:
        raise ValueError("provider reader did not receive exactly one ID")
    provider = history[0]
    if (case == "F") == (provider["queried_id"] == "pid_7K2M"):
        raise ValueError("unexpected mapped ID")
    if denied:
        if (data["gathering"] != "incomplete" or data["assessment"] is not None
                or data["explanation"] is not None or data["explanation_status"] != "skipped"
                or data["route"]["rule_id"] != "R02" or provider["error_code"] != "EACCES"
                or provider["refs"] or any("U1" in c["refs"] for c in calls)):
            raise ValueError("not an actual safe denied read")
        return
    expected_route = "R04" if case == "B" else "R03"
    expected_ref = "U1" if case == "B" else "P3"
    if (len(calls) != 3 or data["gathering"] != "complete" or not data["assessment"]
            or data["explanation_status"] != "accepted" or data["route"]["rule_id"] != expected_route
            or provider["error_code"] or expected_ref not in provider["refs"]
            or (case == "B" and set(provider["refs"]) != {"U1"})
            or not any(c["tool"] == "find_webhook_receipts"
                       and c["queried_id"] == provider["queried_id"] for c in calls)):
        raise ValueError("incomplete investigation")


def check_probe(rows, restricted, *, cases="ABF"):
    required = {f"{source}/{c}" for source in ("internal", "provider", "ingress") for c in cases}
    if set(rows) != required:
        raise ValueError("missing or unexpected fixture")
    for name, row in rows.items():
        blocked = restricted and name.startswith("provider/")
        if (row["uid"] != 1000 or row["gid"] != 1000 or row["owner"] != 0
                or row["mode"] != 0o444 or row["size"] <= 0 or row["write_error"] != errno.EACCES
                or row["error"] != (errno.EACCES if blocked else 0)
                or (blocked and row["sha256"] is not None)
                or (not blocked and not re.fullmatch("[0-9a-f]{64}", row["sha256"] or ""))):
            raise ValueError("invalid fixture identity, access or mode")


def check_containment(report):
    if (report.get("uid") != 1000 or not all(report.get(k) is True
            for k in ("cli", "node", "mcp", "reader_denied", "provider_open"))):
        raise ValueError("missing CLI/Node/guarded child/S04 evidence")


def check_open(report, run_id, revision, denied):
    pids = {report["cli_pid"], report["node_pid"], report["mcp_pid"]}
    if (report["run_id"] != run_id or report["revision"] != revision
            or report["error"] != (errno.EACCES if denied else 0)
            or len(pids) != 3 or min(pids) < 1):
        raise ValueError("provider open not bound to this run")


VERSION = "0.1.12"
MODEL_NAME = "qwen3:4b-instruct"
MODEL = "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
SOURCES = ("internal", "provider", "ingress")


def check_host(platform, docker, seccomp, abi):
    if platform != "linux" or int(docker.split(".")[0]) < 28 or not seccomp or abi < 3:
        raise ValueError("Linux Docker 28+, seccomp and Landlock ABI 3+ required")


def command(*argv, timeout=420):
    result = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{' '.join(argv[:3])} exited {result.returncode}")
    return result.stdout.strip()


def shell(*args):
    return command("openshell", *args)


def preflight():
    if sys.platform != "linux":
        raise ValueError("run on the isolated Linux gateway host")
    host = json.loads(command("docker", "info", "--format", "{{json .}}"))
    abi = ctypes.CDLL(None).syscall(444, 0, 0, 1)
    check_host(host["OSType"], host["ServerVersion"],
               any("seccomp" in s for s in host["SecurityOptions"]), abi)
    if (shell("--version") != f"openshell {VERSION}"
            or f"Version: {VERSION}" not in shell("status")):
        raise ValueError("CLI and local gateway versions must match")
    return {"openshell": VERSION, "docker": host["ServerVersion"], "kernel": host["KernelVersion"]}


def workload(name, image_digest):
    container = command("docker", "ps", "--filter", f"label=openshell.ai/sandbox-name={name}",
                        "--filter", "label=openshell.ai/isolation-role=sandbox", "--format", "{{.ID}}")
    if not re.fullmatch("[0-9a-f]{12}", container):
        raise ValueError("expected one local workload")
    if command("docker", "inspect", "--format", "{{.Image}}", container) != image_digest:
        raise ValueError("wrong workload image")
    sid = command("docker", "inspect", "--format",
                  '{{index .Config.Labels "openshell.ai/sandbox-id"}}', container)
    return container, str(uuid.UUID(sid))


def startup(container, expected):
    logs = subprocess.run(["docker", "logs", container], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, check=True, timeout=20).stdout
    return check_logs(logs, expected)


def execute(name, *args):
    return shell("sandbox", "exec", name, "--no-tty", "--no-login-shell", "--", *args)


def probe(name, denied):
    rows = json.loads(execute(name, "/usr/local/bin/python", "/app/workload.py"))
    check_probe(rows, denied)
    return rows


def check_model(models, selected, digest):
    if not any(m["name"] == selected and m["digest"] == digest for m in models):
        raise ValueError("local model pin not present")
    return digest


def check_offline(data, code):
    if (code != 3 or data["exit_code"] != code or data["gathering"] != "incomplete"
            or data["assessment"] is not None or data["safe_call_summary"]
            or data["route"]["rule_id"] != "R02" or not data["diagnostics"]
            or data["explanation_status"] != "skipped"):
        raise ValueError("expected visible inference failure before gathering")


def inventory(name):
    js = """fetch('http://host.openshell.internal:11434/api/tags',{signal:AbortSignal.timeout(10000)})
      .then(async response => {
          if (!response.ok) throw Error();
          console.log(JSON.stringify((await response.json()).models.map(({name,digest})=>({name,digest}))))
      }).catch(()=>console.log('[]'))"""
    return json.loads(execute(name, "/usr/local/bin/node", "-e", js))


def runtime(name, versions):
    code = ("import sys,json,importlib.metadata as m;"
            "print(json.dumps(dict(python=sys.version.split()[0],mcp=m.version('mcp'))))")
    versions.update(json.loads(execute(name, "/app/.venv/bin/python", "-c", code)))
    node = execute(name, "/usr/local/bin/node", "--version")
    claw = execute(name, "/usr/local/bin/openclaw", "--version")
    if node != "v24.24.0" or "2026.12.13" not in claw:
        raise ValueError("unexpected Node or OpenClaw version")
    versions.update(node=node, openclaw="2026.12.13")


def blocked_reader(name):
    python = """import urllib.error, urllib.request, errno
try:
    urllib.request.urlopen("http://host.openshell.internal:11434/api/tags", timeout=5)
except urllib.error.URLError as failure:
    if getattr(failure.reason, "errno", None) == errno.EACCES:
        print("denied")
"""
    if execute(name, "/app/.venv/bin/python", "-c", python) != "denied":
        raise ValueError("expected kernel denial of unapproved Python request")


def cli_args(name, revision, *, qa=False):
    return ["openshell", "sandbox", "exec", name, "--no-login-shell", "--no-tty",
            "--env", "PAYOUT_DETECTIVE_FIXTURE_ROOT=/evidence",
            "--env", f"PAYOUT_DETECTIVE_REVISION={revision}",
            "--env", "PAYOUT_DETECTIVE_DIAGNOSTICS=1",
            *(["--env", "PAYOUT_DETECTIVE_QA=1"] if qa else []),
            "--env", "TMPDIR=/sandbox", "--", "/app/.venv/bin/payout-detective", "po_1042"]


def run_cli(name, case, revision):
    execute(name, "/usr/bin/test", "!", "-e", "/sandbox/.reader-proof")
    args = cli_args(name, revision)
    output = subprocess.run(args, timeout=420, capture_output=True, text=True,
                            stdin=subprocess.DEVNULL)
    diagnostics = [s for s in output.stderr.splitlines() if s.startswith("PD_RESULT ")]
    if len(diagnostics) != 1:
        raise ValueError(f"missing CLI diagnostics (exit {output.returncode})")
    result = json.loads(diagnostics[0].removeprefix("PD_RESULT "))
    if case == "offline":
        check_offline(result, output.returncode)
        return {"endpoint_off": {"failed": True, "fallback": False, "provider_outage": False},
                "exit_code": output.returncode, "diagnostics": result["diagnostics"]}
    try:
        check_outcome(case, result, output.returncode)
    except ValueError:
        keys = ("run_id", "exit_code", "gathering", "explanation_status", "diagnostics",
                "safe_call_summary", "handler_events")
        print(json.dumps({k: result.get(k) for k in keys}), file=sys.stderr)
        raise
    containment = json.loads(execute(name, "/bin/cat", "/sandbox/.reader-proof"))
    check_containment(containment)
    check_open(containment, result["run_id"], revision, case == "denied")
    return {"stdout": output.stdout, "result": result, "exit_code": output.returncode,
            "containment": containment}


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def investigate(image, case, probe_only):
    versions = preflight()
    denied = case == "denied"
    revision = "A" if case in ("denied", "restored", "offline", "network") else case
    name = "pd-" + uuid.uuid4().hex[:12]
    expected = policy(denied)
    digest = command("docker", "image", "inspect", "--format", "{{.Id}}", image)
    if not re.fullmatch("sha256:[0-9a-f]{64}", digest):
        raise ValueError("no immutable image ID")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "policy.yaml"
        path.write_text(json.dumps(expected))
        with disposable(shell, name, image, str(path)):
            container, sid = workload(name, digest)
            response = json.loads(shell("policy", "get", name, "--full", "-o", "json"))
            if (response["status"] != "effective" or response["sandbox"] != name
                    or response["active_version"] != response["version"]):
                raise ValueError("policy not active")
            check_effective(response["policy"], expected)
            startup(container, expected)
            before = probe(name, denied)
            data = {"case": "restricted" if denied else case, "sandbox_id": sid,
                    "image_digest": digest, "versions": versions,
                    "effective_policy": response["policy"], "probe": before[f"provider/{revision}"],
                    "policy_hash": response["hash"], "started": timestamp(), "probe_only": probe_only}
            if not probe_only:
                runtime(name, versions)
                if case == "offline":
                    with socket.socket() as sock:
                        if sock.connect_ex(("127.0.0.1", 11434)) == 0 or inventory(name):
                            raise ValueError("test endpoint still available")
                else:
                    data["model_digest"] = check_model(inventory(name), MODEL_NAME, MODEL)
                    blocked_reader(name)
                    data["reader_network_denied"] = True
                data["started"] = timestamp()
                if case != "network":
                    data.update(run_cli(name, case, revision))
            data["finished"] = timestamp()
            after = probe(name, denied)
            if before != after:
                raise ValueError("fixture change")
            for stage, rows in (("before", before), ("after", after)):
                data[f"probes_{stage}"] = rows
                data[f"fixture_{stage}"] = {s: rows[f"{s}/{revision}"]["sha256"] for s in SOURCES}
            data["landlock"] = startup(container, expected)
            check_effective(json.loads(shell("policy", "get", name, "--full", "-o", "json"))["policy"],
                            expected)
    return {**data, "cleanup": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--case", choices=("A", "F", "B", "denied", "restored"))
    group.add_argument("--probe-series", action="store_true")
    group.add_argument("--control", choices=("network", "offline", "interrupt"))
    args = parser.parse_args()
    if args.control == "interrupt":
        preflight()
        name = "pd-" + uuid.uuid4().hex[:12]
        try:
            with disposable(shell, name, args.image, str(Path(__file__).with_name("policy.yaml"))):
                signal.raise_signal(signal.SIGINT)
        except KeyboardInterrupt:
            print(json.dumps({"interruption_cleanup": True, "name": name}))
    elif args.control:
        print(json.dumps(investigate(args.image, args.control, False)))
    elif args.probe_series:
        runs = [investigate(args.image, key, True) for key in ("A", "denied", "restored")]
        if len({r["image_digest"] for r in runs}) != 1 or len({r["sandbox_id"] for r in runs}) != 3:
            raise ValueError("reuse the image in three different sandboxes")
        check_pair(runs[0]["probe"], runs[1]["probe"])
        if runs[0]["fixture_before"] != runs[2]["fixture_after"]:
            raise ValueError("restored fixture mismatch")
        print(json.dumps(runs))
    else:
        result = investigate(args.image, args.case, False)
        print(json.dumps(result))
        return result["exit_code"]


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())
