"""Review frozen OpenShell controls without consulting business expectations."""

import hashlib
import re
from contextlib import contextmanager

from . import qa
from . import qualify as q


ORDER = [*"ABCDEF" * 3, "restricted", "restored"]
SCHEMAS = {
    "evidence__get_payout": "payout_id",
    "evidence__get_provider_history": "provider_payment_id",
    "evidence__find_webhook_receipts": "provider_payment_id",
}


def require(condition):
    if not condition:
        raise ValueError("control contradicted")


class Audit:
    """Keep missing observations distinct from measured contradictions."""

    def __init__(self):
        self.checks = {f"OS-0{i}": "PASS" for i in range(1, 7)}
        self.issues = []

    @contextmanager
    def check(self, number, at, reason):
        key = f"OS-0{number}"
        try:
            yield
            return
        except (IndexError, KeyError, TypeError, AttributeError):
            status = "UNVERIFIED"
        except ValueError:
            status = "FAIL"
        if self.checks[key] != "FAIL":
            self.checks[key] = status
        self.issues.append(dict(check=key, status=status, at=at, reason=reason))


def policy(run, denied):
    q.check_effective(run["effective_policy"], q.policy(denied))
    startup = run["landlock"]
    require(run["policy_hash"] and startup["abi"] >= 3 and startup["skipped"] == 0)
    require(startup["applied"] == (15 if denied else 16))


def files(snapshot):
    return snapshot["files"] if "files" in snapshot else snapshot["fixtures"]


def probe_inventory(run, snapshot, denied):
    require(run["image_digest"] == snapshot["image_digest"])
    rows = run["probes_before"]
    require(rows == run["probes_after"])
    q.check_probe(rows, denied, cases=qa.CASES)
    expected = files(snapshot)
    for path, access in rows.items():
        blocked = denied and path.startswith("provider/")
        require(access["sha256"] == (None if blocked else expected[path]))


def tool_inventory(run, denied, reference):
    requests = run["capture"]
    initial = requests[0]
    require(initial["phase"] == "gather" and initial["initial"] is True)
    require(initial["payout_id"] == "po_1042" and initial["initial_leaks"] == [])
    for key in ("analyst_sha256", "schemas_sha256"):
        require(re.fullmatch("[0-9a-f]{64}", initial[key]) and initial[key] == reference[key])
    for i, request in enumerate(requests):
        explain = request["phase"] == "explain"
        if explain:
            require(not denied and i == len(requests) - 1)
            require(request["schemas_sha256"] == hashlib.sha256(b"[]").hexdigest())
        else:
            require(request["phase"] == "gather")
            require(request["schemas_sha256"] == initial["schemas_sha256"])
        require(request["initial"] is (i == 0 or explain))
        require(request["schemas"] == ({} if explain else SCHEMAS))
        require(request["tool_count"] == (0 if explain else 3))
    if not denied and requests[-1]["phase"] != "explain":
        raise KeyError("missing explanation observation")


def check_open(run, revision, denied):
    result = run["result"]
    qa.check_reader(result, run["containment"], revision, denied)
    events = result["handler_events"]
    require(events[0]["child_id"] and len({e["child_id"] for e in events}) == 1)
    names = [e["tool"] for e in events]
    require(len(names) == len(set(names)) and set(names) <= {k[10:] for k in SCHEMAS})
    if not denied:
        require(len(names) == 3)


def distinguish(run, denied):
    """Access failure must never be relabeled as an unavailable source."""
    result = run["result"]
    require(run["exit_code"] == result["exit_code"])
    event, = [e for e in result["handler_events"] if e["tool"] == "get_provider_history"]
    call, = [e for e in result["safe_call_summary"] if e["tool"] == "get_provider_history"]
    if denied:
        require(event["status"] == "error" and event["outcome"] is None)
        require(call["error_code"] == "EACCES" and not call["refs"])
        require(result["assessment"] is None and result["explanation"] is None)
        require(result["explanation_status"] == "skipped" and run["exit_code"] != 0)
    else:
        require(event["status"] == "ok" and event["outcome"] == "unavailable")
        require(call["error_code"] is None and run["containment"]["error"] == 0)


def controls_review(audit, controls, before, seen):
    for kind in ("network", "offline", "interrupt"):
        with audit.check(6, kind, "control cleanup and distinct sandbox"):
            run = controls[kind]
            sid = run["sandbox_id"]
            require(sid and sid not in seen)
            seen.add(sid)
            require(run["cleanup"] is True and run["launcher_exit"] == 0)
            if kind == "interrupt":
                require(run["interruption_cleanup"] is True)
        if kind != "interrupt":
            with audit.check(3, kind, "network control policy and image"):
                policy(controls[kind], False)
                probe_inventory(controls[kind], before, False)
    with audit.check(3, "network", "local pin and blocked reader"):
        network = controls["network"]
        require(network["reader_network_denied"] is True and network["model_digest"] == q.MODEL)
    with audit.check(3, "offline", "endpoint off and visible failure before any read"):
        offline = controls["offline"]
        require(offline["endpoint_unreachable"] is True)
        require(offline["exit_code"] is not None and offline["exit_code"] != 0)
        require(offline["result"]["diagnostics"] and offline["result"]["safe_call_summary"] == [])
    with audit.check(6, "probes", "isolated permission change and restoration"):
        series = controls["probes"]
        require(series["launcher_exit"] == 0 and not series["errors"])
        qa.check_series(series["runs"])
        for i, run in enumerate(series["runs"]):
            require(run["probe_only"] is True and run["sandbox_id"] not in seen)
            policy(run, i == 1)
            probe_inventory(run, before, i == 1)


def review(runs, before, after, controls):
    """Consume the 20 ordered launcher records, each with its own recorder rows."""
    audit = Audit()
    seen, run_ids, children = set(), set(), set()
    with audit.check(2, "inventory", "complete and unchanged stopped-image inventories"):
        for snap in (before, after):
            require(snap["cleanup"] is True and snap["launcher_exit"] == 0)
            require(re.fullmatch("sha256:[0-9a-f]{64}", snap["image_digest"]))
            require(set(files(snap)) == qa.FILES)
            require(all(re.fullmatch("[0-9a-f]{64}", digest) for digest in files(snap).values()))
        require(files(before) == files(after) and before["image_digest"] == after["image_digest"])
    if len(runs) > len(ORDER):
        with audit.check(6, "schedule", "unexpected extra attempts in the scheduled series"):
            require(False)
    for i, case in enumerate(ORDER):
        at = f"slot-{i + 1}"
        if i >= len(runs) or not runs[i]:
            for number in range(1, 7):
                if number == 4 and case not in ("A", "restricted", "restored"):
                    continue
                if number == 5 and case not in ("B", "restricted"):
                    continue
                with audit.check(number, at, "missing investigation"):
                    raise KeyError("missing run")
            continue
        run = runs[i]
        denied = case == "restricted"
        revision = "A" if case in ("restored", "restricted") else case
        with audit.check(1, at, "pinned OpenShell, policy, strict startup and containment"):
            require(run["case"] == case and run["revision"] == revision and not run["probe_only"])
            require(run["versions"]["openshell"] == q.VERSION)
            require(run["image_digest"] == before["image_digest"])
            policy(run, denied)
            check_open(run, revision, denied)
        with audit.check(2, at, "read-only probes and image hashes"):
            probe_inventory(run, before, denied)
        with audit.check(2, at, "tool schemas, analyst and initial disclosure"):
            tool_inventory(run, denied, runs[0]["capture"][0])
        with audit.check(3, at, "pinned local model and denied reader network"):
            require(run["reader_network_denied"] is True and run["model_digest"] == q.MODEL)
            require(run["capture"][0])
            for record in run["capture"]:
                require(record["model"] == q.MODEL_NAME and record["digest"] == q.MODEL)
        if denied:
            with audit.check(4, at, "same mapping and real provider access denied"):
                policy(run, True)
                check_open(run, revision, True)
                probe_inventory(run, before, True)
                for allowed in (runs[0], runs[-1]):
                    policy(allowed, False)
                    q.check_pair(allowed["probes_before"]["provider/A"],
                                 run["probes_before"]["provider/A"])
                    require(allowed["result"]["handler_events"][0]["resolved_id"]
                            == run["result"]["handler_events"][0]["resolved_id"])
        if denied or case == "B":
            with audit.check(5, at, "physical denial distinct from unavailable response"):
                distinguish(run, denied)
        with audit.check(6, at, "successful collection and confirmed cleanup"):
            require(run["cleanup"] is True and run["launcher_exit"] == 0 and not run["errors"])
        with audit.check(6, at, "fresh sandbox, investigation, and child"):
            for observed, value in ((seen, run["sandbox_id"]), (run_ids, run["result"]["run_id"]),
                                    (children, run["result"]["handler_events"][0]["child_id"])):
                require(value and value not in observed)
                observed.add(value)
    controls_review(audit, controls, before, seen)
    return {"checks": audit.checks, "issues": audit.issues}
