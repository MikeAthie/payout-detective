"""Check the fixed public OpenShell recording offline. Does not start a sandbox."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
CASES = ("A", "F", "B", "denied", "restored")
SOURCES = ("internal", "provider", "ingress")
# Canonical JSON fingerprint of this release. This is not a digital signature.
SNAPSHOT = "5eaf872fc5f001742519673b895bdd60d1402041066f93f9833c9eabe04ddad6"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "duplicate JSON name")
    return result


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def check_policy(capture, runs, root):
    baseline = read(root / "openshell" / "policy.yaml")
    policies = capture["policies"]  # Effective OpenShell hashes, not raw YAML hashes.
    normal, restricted = runs["A"]["policy_hash"], runs["denied"]["policy_hash"]
    require(set(policies) == {normal, restricted}, "unexpected effective policy")
    require(policies[normal] == baseline, "checked-in policy differs from capture")
    baseline["filesystem_policy"]["read_only"].remove("/evidence/provider")
    require(policies[restricted] == baseline, "more than the provider read grant changed")
    for case, run in runs.items():
        denied = case == "denied"
        require(run["policy_hash"] == (restricted if denied else normal)
                and run["provider_grant"] is (not denied), f"{case}: grant")
        require(run["landlock"] == {"abi": 4, "applied": 15 if denied else 16, "skipped": 0},
                f"{case}: unexpected Landlock startup")


def check_files(case, run, inventory, root):
    revision = case if case in ("F", "B") else "A"
    require(run["fixture_revision"] == revision, f"{case}: revision")
    denied = case == "denied"
    sizes = {}
    records = {}
    for source in SOURCES:
        key = f"{source}/{revision}"
        path = root / "fixtures" / f"{key}.json"
        data = path.read_bytes()
        sizes[source] = len(data)
        records[source] = json.loads(data, object_pairs_hook=unique)
        digest = hashlib.sha256(data).hexdigest()
        require(inventory[key] == digest, f"{case}: image and fixture differ")
        observed = None if denied and source == "provider" else digest
        require(run["fixture_reads"][source] == observed, f"{case}: fixture read")

    expected_errno = 13 if denied else 0
    require(run["reader_errno"] == expected_errno, f"{case}: actual handler open")
    require(run["probe"] == {
        "uid": 1000, "gid": 1000, "owner": 0, "mode": 0o444, "size": sizes["provider"],
        "error": expected_errno, "write_error": 13, "sha256": run["fixture_reads"]["provider"],
    }, f"{case}: independent provider probe")
    return records


def check_calls(case, run, records):
    internal, history, ingress = run["calls"]
    mapping = records["internal"]["records"][0]
    pid = mapping["provider_payment_id"]
    require(internal["queried_id"] == run["payout_id"] == mapping["payment_id"]
            and internal["tool"] == "get_payout" and internal["refs"] == ["LQ1", "L1"],
            f"{case}: internal lookup")
    require(history["tool"] == "get_provider_history" and history["queried_id"] == pid
            and ingress["tool"] == "find_webhook_receipts" and ingress["queried_id"] == pid
            and records["provider"]["payment_id"] == records["ingress"]["records"][0]["payment_id"] == pid,
            f"{case}: downstream ID")
    require(not run["initial_leaks"] and run["gather_tools"] == 3, f"{case}: first request")
    denied = case == "denied"
    require(run["explain_tools"] == (None if denied else 0)
            and run["explanation_status"] == ("skipped" if denied else "accepted"),
            f"{case}: explanation")
    require(records["provider"]["available"] is (case != "B"), f"{case}: provider state")
    expected_refs = ["U1"] if case == "B" else ["PQ1", "P1", "P2", "P3"]
    require(history["refs"] == ([] if denied else expected_refs)
            and history["error_code"] == ("EACCES" if denied else None), f"{case}: provider read")
    return pid


def check_result(case, run):
    rule, owner, marker = {
        "B": ("R04", "Payments Operations", "Recheck the provider. [U1]"),
        "denied": ("R02", "Support", "No financial verdict."),
    }.get(case, ("R03", "Payments Operations", "The provider recorded a return. [P3]"))
    route, note = run["route"], run["note"]
    require(route["rule_id"] == rule and route["primary"] == owner
            and route["disposition"] == "keep_open" and run["exit_code"] == (3 if case == "denied" else 0),
            f"{case}: handoff or exit")
    require(marker in note and f"Keep the ticket open ({rule})" in note
            and "Do not resend the payout or promise a refund." in note, f"{case}: note")
    require(run["cleanup"] and run["reader_network_denied"], f"{case}: containment")


def verify(data, root):
    runs, capture, controls = data["runs"], data["capture"], data["controls"]
    require(set(runs) == set(CASES), "expected five recorded runs")
    check_policy(capture, runs, root)
    ids = {}
    for case in CASES:
        run = runs[case]
        records = check_files(case, run, capture["image_fixtures"], root)
        ids[case] = check_calls(case, run, records)
        check_result(case, run)
    for field in ("analyst_sha256", "schemas_sha256", "payout_id"):
        require(len({r[field] for r in runs.values()}) == 1, f"changed {field}")
    baseline = runs["A"]["note"]
    require(ids["A"] != ids["F"] and baseline.replace(ids["A"], ids["F"]) == runs["F"]["note"],
            "rotated ID changed the business result")
    require(runs["restored"]["note"] == baseline, "restoration did not reproduce baseline")
    network = controls["network"]
    require(network["model_digest"] == capture["model_digest"]
            and network["reader_network_denied"] and network["cleanup"], "network control")
    offline = controls["offline"]
    require(offline["endpoint_off"] == {"failed": True, "fallback": False, "provider_outage": False}
            and offline["exit_code"] == 3 and offline["cleanup"], "offline inference control")
    require(controls["interrupt"]["interruption_cleanup"], "interruption cleanup")
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    require(hashlib.sha256(canonical).hexdigest() == SNAPSHOT, "published recording changed")


def report(data):
    print("PASS | Recorded OpenShell investigations | offline verification")
    print("Case      Grant  Paths/skipped  Probe    Reader   Rule  Exit   CLI time")
    for case in CASES:
        r = data["runs"][case]
        grant = "read" if r["provider_grant"] else "none"
        paths = "{applied}/{skipped}".format(**r["landlock"])
        probe = "EACCES" if r["probe"]["error"] else "OK"
        reader = "EACCES" if r["reader_errno"] else r["calls"][1]["refs"][-1]
        print(f"{case:9} {grant:6} {paths:14} {probe:8} {reader:8} "
              f"{r['route']['rule_id']:5} {r['exit_code']:4} {r['elapsed_ms']/1000:8.3f}s")
    print("A -> denied -> restored: 16 -> 15 -> 16 paths. Same provider file.")
    print("SHA-256 before and after:", data["runs"]["A"]["probe"]["sha256"])
    print("Network: model reachable, reader blocked. Endpoint off: no fallback.")
    print("No new model or sandbox was started. See docs/evidence/Proof.md.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--note", choices=CASES, help="print one verified recorded note")
    args = parser.parse_args()
    try:
        data = read(HERE / "evidence.json")
        verify(data, HERE.parent)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError) as error:
        reason = str(error) if type(error) is ValueError else "invalid input or missing files"
        parser.error("verification failed: " + reason)
    if args.note:
        print("Verified recorded note. No live execution.", file=sys.stderr)
        sys.stdout.write(data["runs"][args.note]["note"])
    else:
        report(data)


if __name__ == "__main__":
    main()
