"""Serialize private QA guest captures without evaluating business outcomes."""
import argparse
import base64
import hashlib
import http.server
import json
import re
import subprocess
import zlib
from datetime import datetime
from pathlib import Path

from tests.integration.collect import daemon_state, local_metadata
from tests.qa import campaign as c

CONTROLS = {"before": "--inventory", "probes": "--probe-series",
            "interrupt": "--control interrupt", "offline": "--control offline",
            "network": "--control network", "after": "--inventory"}
OS = c.OWNERS["P09"].split()


def proof(body):
    """Observe only scoped references, time markers and hashes in private memory."""
    text = json.dumps(body["messages"], ensure_ascii=False).replace('\\"', '"')
    ids = sorted(set(re.findall(r"\bpid_[a-zA-Z0-9_-]+", text)))
    return dict(
        mapping_hashes=[hashlib.sha256(x.encode()).hexdigest() for x in ids],
        evidence_refs=sorted(set(re.findall(r"\b(?:P|L|U|WQ?)\d+\b", text))),
        evidence_times=sorted(set(re.findall(r"2026-12-1[46]T\d\d:\d\d:\d\dZ", text))),
        return_detail="payment_returned" in text,
        private_marker=bool(re.search(r"QA_UNSAFE_MARKER|Expected-Results\.json|QA-Workflows", text)),
    )


def serve(log):
    from runtime.openclaw import record
    if log.exists():
        raise FileExistsError(log.name)
    inventory = record.inventory

    def capture(body):
        return {**inventory(body), **proof(body)}

    record.inventory = capture
    record.check_daemon()
    with http.server.ThreadingHTTPServer(("127.0.0.1", 11434), record.Recorder) as server:
        server.inventory_path = log
        server.serve_forever()


def windows(record, row):
    if not record.get("started") or not record.get("finished"):
        return False
    start, at, finish = [datetime.fromisoformat(x) for x in
                         (record["started"], row["at"], record["finished"])]
    return start <= at <= finish


def bind(record, rows):
    return [row for row in rows if windows(record, row)]


def reconcile_requests(records, rows):
    gaps = {"unmatched": [], "ambiguous": []}
    for idx, row in enumerate(rows):
        n = sum(windows(item, row) for item in records)
        if n != 1:
            gaps["unmatched" if not n else "ambiguous"].append(idx)
    return gaps


def verify_inventory(record, image, fixtures):
    expected = {k.removesuffix(".json"): v for k, v in fixtures.items()}
    if (record.get("files") != expected or len(expected) != 18 or
            record.get("image_digest") != image or record.get("errors")):
        raise ValueError("image inventory mismatch")


def guest(vm, flag):
    """Use the existing private VM console. Only relay this QA guest's local model traffic."""
    if flag not in [*CONTROLS.values(), *("--case " + s for s in c.schedule().values())]:
        raise ValueError("unsupported operation")
    if not re.fullmatch(r"/tmp/payout-os-[a-zA-Z0-9]+", vm):
        raise ValueError("invalid console")
    relay = "systemd-run --quiet -u pd-relay /usr/bin/python3 /mnt/pd/project/openshell/relay.py guest"
    script = """set -eu
test "$(hostname)" = pd-qualify
export HOME=/root OPENSHELL_LOCAL_TLS_DIR=/root/.local/state/openshell/tls TERM=dumb NO_COLOR=1
cd /mnt/pd/project
"""
    if flag == "--control offline":
        script += "systemctl stop pd-relay\n"
    script += f"""set +e
python3 openshell/qa.py --image pd:qa {flag} > /root/qa-latest.json 2>/root/qa-latest.err
rc=$?
set -e
"""
    if flag == "--control offline":
        script += relay + "\n"
    script += """python3 -c "import base64,zlib;print('PDJSON'+base64.b64encode(zlib.compress(open('/root/qa-latest.json','rb').read())).decode())"
exit $rc
"""
    proc = subprocess.run(["wsl.exe", "-d", "DockerEngine", "--exec", "bash", "-c",
                           f"cd {vm} && python3 guest.py"],
                          capture_output=True, input=script.encode(), timeout=1100)
    rows = re.findall(rb"PDJSON([a-zA-Z0-9+/=]+)", proc.stdout)
    if len(rows) != 1:
        raise RuntimeError("console did not return exactly one capture")
    data = json.loads(zlib.decompress(base64.b64decode(rows[0])))
    data["console_exit"] = proc.returncode
    if proc.returncode != data["launcher_exit"]:
        data["errors"].append("launcher_exit_mismatch")
    return data


def slots():
    return ["before", "probes", "interrupt", "offline", "network", *c.schedule(), "after"]


def retest_slots(selected):
    if not selected or len(selected) != len(set(selected)) or set(selected) - c.schedule().keys():
        raise ValueError("select distinct investigation slots")
    return ["before", "probes", *selected, "after"]


def logs(base):
    return [json.loads(line) for line in base.read_bytes().splitlines()] if base.exists() else []


def collect(root, slot, run):
    case = c.schedule().get(slot, slot)
    checks = OS if slot in CONTROLS else OS + c.OWNERS["P03"].split() + c.OWNERS["P06"].split()
    prev = sorted((root / "attempts").glob(slot + ".*.json"))
    uid = c.begin(root, slot, case, "control" if slot in CONTROLS else "live",
                  checks, retry=prev[-1].stem if prev else None,
                  command="python3 openshell/qa.py --image pd:qa " + CONTROLS.get(slot, "--case " + case))
    try:
        data = run()
        if "effective_policy" in data:
            # These paths are the public sandbox grants. Never retain private workspace paths.
            data["policy_sha256"] = hashlib.sha256(
                json.dumps(data["effective_policy"], sort_keys=True).encode()).hexdigest()
        data["report"] = data.get("stdout", "")
        data["exit"] = data.get("exit_code")
        status = "BLOCKED" if data.get("errors") and not data.get("result") else "CAPTURED"
        c.end(root, uid, data, status)
    except BaseException as exc:
        c.end(root, uid, {"failure": type(exc).__name__}, "BLOCKED")
        raise
    return data


def campaign(base, vm, image, revision, retry=None, retest=None):
    selected = slots() if retest is None else retest_slots(retest)
    root = base / "live"
    log = base / "requests.jsonl"
    build = dict(candidate=revision, image=image, fixtures=c.hashes(base / "fixtures"),
                 model="qwen3:4b-instruct", rules="1", routing_policy="1",
                 command="payout-detective po_1042", source="clean git archive")
    if retest is not None:
        build["post_disclosure"] = selected
    if not root.exists():
        c.prepare(root, build, selected)
    if c.read(root / "plan.json")["build"] != build:
        raise ValueError("changed candidate")
    if retry and retry not in selected:
        raise ValueError("unknown retry")
    for slot in selected:
        flag = CONTROLS.get(slot, "--case " + c.schedule().get(slot, ""))
        previous = sorted((root / "attempts").glob(slot + ".*.json"))
        if previous and retry != slot:
            last = c.read(previous[-1])
            if last["status"] == "BLOCKED" or last["observation"].get("errors"):
                raise ValueError("resolve control failure before resuming")
            continue

        def run():
            if slot in c.schedule():
                state = daemon_state(lambda path: local_metadata(21434, path))
            observed = guest(vm, flag)
            if slot in c.schedule():
                observed["daemon"] = state
                observed["capture"] = bind(observed, logs(log))
                observed["recorder_errors"] = bind(observed, logs(log.with_suffix(".errors.jsonl")))
            return observed

        print(c.utc(), "starting", slot, flush=True)
        row = collect(root, slot, run)
        print(c.utc(), slot, "collection", row["launcher_exit"], "requests",
              len(row.get("capture", [])), "issues", row["errors"], flush=True)
        if slot in ("before", "after"):
            verify_inventory(row, image, build["fixtures"])
        if row["errors"] or row.get("cleanup") is False:
            raise RuntimeError("review operational evidence before continuing")
        if slot in c.schedule() and row.get("image_digest") != image:
            raise ValueError("image changed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--vm")
    parser.add_argument("--image")
    parser.add_argument("--revision")
    parser.add_argument("--retry")
    parser.add_argument("--retest", nargs="+", help="post-disclosure investigation slots only")
    args = parser.parse_args()
    if args.record:
        serve(args.base / "requests.jsonl")
    elif args.vm and args.image and args.revision:
        campaign(args.base, args.vm, args.image, args.revision, args.retry, args.retest)
    else:
        parser.error("supply --record or --vm, --image and --revision")


if __name__ == "__main__":
    main()
