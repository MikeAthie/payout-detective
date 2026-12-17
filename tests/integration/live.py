"""Host-only review of sanitized OpenShell evidence, separate from pytest."""

import argparse
import hashlib
import json
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from .oracle import PAYMENT, TOOLS, check_calls, check_result


def check_handlers(case, result, payment):
    calls = result["safe_call_summary"]
    events = result["handler_events"]
    pairs = [(c["tool"], c["queried_id"]) for c in calls]
    denied = case == "restricted"
    if denied:
        assert payment == PAYMENT
        assert pairs[0:1] == [("get_payout", "po_1042")]
        assert ("get_provider_history", PAYMENT) in pairs
        assert len(pairs) == len(set(pairs))
        assert set(pairs[1:]) <= {("get_provider_history", PAYMENT), ("find_webhook_receipts", PAYMENT)}
    else:
        check_calls(case, payment, pairs)

    assert len(calls) == len(events)
    child = events[0]["child_id"]
    assert re.fullmatch("[0-9a-f]{32}", child)
    previous = None
    for i, (event, call) in enumerate(zip(events, calls, strict=True), 1):
        name = call["tool"]
        assert (event["child_id"], event["sequence"], event["tool"]) == (child, i, name)
        start = datetime.fromisoformat(event["started_at"])
        end = datetime.fromisoformat(event["retrieved_at"])
        assert start.tzinfo and end.tzinfo and start <= end
        assert previous is None or previous <= start
        previous = end
        provider = name == "get_provider_history"
        if denied and provider:
            assert (event["status"], event["outcome"]) == ("error", None)
            assert call["error_code"] == "EACCES" and call["refs"] == []
            continue
        assert call["error_code"] is None and event["status"] == "ok"
        outage = provider and case == "B"
        assert event["outcome"] == ("unavailable" if outage else "ok")
        expected = {
            "get_payout": ["LQ1", "L1"],
            "get_provider_history": ["U1"] if outage else ["PQ1", "P1", "P2", "P3"],
            "find_webhook_receipts": ["WQ1", "W1"],
        }
        assert sorted(call["refs"]) == sorted(expected[name])
    return child


def check_containment(report, expected_uid):
    assert report["uid"] == expected_uid and expected_uid > 0
    for key in ("cli", "node", "mcp", "reader_denied", "provider_open"):
        assert report[key] is True


def check_pair(allowed, restricted):
    expected = json.loads((Path(__file__).resolve().parents[2] / "openshell/policy.yaml").read_text())
    assert expected["landlock"]["compatibility"] == "hard_requirement"
    fs = expected["filesystem_policy"]
    assert not {"/", "/evidence"}.intersection(fs["read_only"])
    assert fs["read_write"] == ["/sandbox", "/dev/null"]
    assert {p for p in fs["read_only"] if p.startswith("/evidence/")} == {
        "/evidence/internal", "/evidence/provider", "/evidence/ingress",
    }
    reduced = deepcopy(expected)
    reduced["filesystem_policy"]["read_only"].remove("/evidence/provider")
    for run, policy in ((allowed, expected), (restricted, reduced)):
        assert run["effective_policy"] == policy
        landlock = run["landlock"]
        assert landlock["abi"] >= 3 and landlock["skipped"] == 0
        # The pinned Docker driver adds exactly three read-only CA paths.
        grants = policy["filesystem_policy"]
        assert landlock["applied"] == len(grants["read_only"]) + len(grants["read_write"]) + 3
        assert run["probe"]["write_error"] == 13
    a, denied = allowed["probe"], restricted["probe"]
    assert a["uid"] > 0 and a["gid"] > 0 and a["owner"] == 0
    assert a["mode"] == 0o444 and a["size"] > 0
    assert all(denied[key] == a[key] for key in ("uid", "gid", "owner", "mode", "size"))
    assert a["error"] == 0 and re.fullmatch("[0-9a-f]{64}", a["sha256"])
    assert denied["error"] == 13 and denied["sha256"] is None


def check_capture(capture, denied):
    assert re.fullmatch("[a-f0-9]{64}", capture["prompt_sha256"])
    assert capture["payout_id"] == "po_1042" and capture["initial_leaks"] == []
    assert capture["gather"]
    for schemas in capture["gather"]:
        assert schemas == {name: [arg] for name, arg in TOOLS.items()}
    assert capture["explain"] == ([] if denied else [{}])


def check_inventory(entry):
    """Consume only S02 record.py JSONL rows isolated to one workload."""
    rows = entry["capture"]
    events = entry["result"]["handler_events"]
    denied = entry["case"] == "restricted"
    assert len(rows) >= (1 if denied else 3)
    assert rows[0]["phase"] == "gather" and rows[0]["initial"] is True
    timestamps = [datetime.fromisoformat(row["at"]) for row in rows]
    assert timestamps == sorted(timestamps)
    assert timestamps[0] <= datetime.fromisoformat(events[0]["started_at"])
    if not denied:
        assert timestamps[-1] >= datetime.fromisoformat(events[-1]["retrieved_at"])
    # Only recorder observations can establish what reached the model.
    initial = rows[0]
    assert {"payout_id", "initial_leaks"} <= initial.keys()
    for key in ("prompt_sha256", "analyst_sha256", "schemas_sha256", "request_sha256"):
        assert key in initial and re.fullmatch("[0-9a-f]{64}", initial[key] or ""), key
    assert rows[0]["request_sha256"] == rows[0]["prompt_sha256"]
    capture = {
        "payout_id": rows[0]["payout_id"],
        "initial_leaks": rows[0]["initial_leaks"],
        "prompt_sha256": rows[0]["prompt_sha256"], "gather": [], "explain": [],
    }
    for i, row in enumerate(rows):
        assert re.fullmatch("[0-9a-f]{64}", row.get("request_sha256") or ""), "request_sha256"
        assert row["model"] == entry["model"]
        assert row["digest"] == entry["model_digest"].removeprefix("sha256:")
        explaining = not denied and i == len(rows) - 1
        phase = "explain" if explaining else "gather"
        assert row["phase"] == phase and row["initial"] is (i == 0 or explaining)
        # The recorder hashes the full tool array for each model request.
        expected = hashlib.sha256(b"[]").hexdigest() if explaining else initial["schemas_sha256"]
        assert row.get("schemas_sha256") == expected, "schemas_sha256"
        assert i == 0 or row["prompt_sha256"] is None
        assert row["tool_count"] == len(row["schemas"])
        assert all(key.startswith("evidence__") for key in row["schemas"])
        capture[phase].append({
            key.removeprefix("evidence__"): [value] for key, value in row["schemas"].items()
        })
    check_capture(capture, denied)
    return initial["analyst_sha256"]


def check_analyst_series(runs):
    """Only OpenClaw's timestamp framing may vary around the active request."""
    assert [entry["case"] for entry in runs] == ["A", "F", "B", "restricted", "restored"]
    analysts = [check_inventory(entry) for entry in runs]
    schemas = [entry["capture"][0]["schemas_sha256"] for entry in runs]
    assert len(set(analysts)) == 1, "analyst prompt bytes changed"
    assert len(set(schemas)) == 1, "gathering tool definitions changed"


def parse_bundle(text):
    def unique(pairs):
        data = {}
        for name, value in pairs:
            if name in data or name in {
                "turn_token", "prompt", "messages", "raw", "arguments_json", "manifest",
                "api_key", "token", "trace_dir", "workspace", "model_text", "stderr",
            }:
                raise ValueError("duplicate or private field")
            data[name] = value
        return data

    return json.loads(text, object_pairs_hook=unique)


def review(bundle):
    """Check consistency of observations. Source logs still require provenance review."""
    if not __debug__:
        raise ValueError("do not disable checks")
    assert bundle["kind"] == "openshell-openclaw", "missing live provenance"
    runs = bundle["runs"]
    assert [r["case"] for r in runs] == ["A", "F", "B", "restricted", "restored"], "need restored A"
    from .collect import check_controls, check_probes, process_map
    from .transport import FIXTURES, compare_local_sources, hashes

    compare_local_sources()
    baseline, rotated, outage, denied, restored = runs
    check_pair(baseline, denied)
    check_pair(restored, denied)
    assert baseline["probe"] == restored["probe"]
    assert baseline["probe"]["sha256"] == hashes("A")["provider"]
    children = set()
    check_analyst_series(runs)
    last_finish = datetime.fromisoformat(bundle["image_before"]["at"])
    last_snapshot = datetime.fromisoformat(bundle["image_after"]["at"])
    assert len({r["sandbox_id"] for r in runs}) == len(runs)
    assert len({r["result"]["run_id"] for r in runs}) == len(runs)
    for key in ("image_digest", "model_digest"):
        assert re.fullmatch("(sha256:)?[0-9a-f]{64}", baseline[key])
    for key in ("openshell", "openclaw", "ollama", "python", "mcp"):
        assert baseline["versions"][key]
    for entry in runs:
        name = entry["case"]
        revision = "A" if name in ("restored", "restricted") else name
        result = entry["result"]
        assert entry["sandbox_id"] and result["run_id"]
        assert entry["exit_code"] == result["exit_code"]
        assert entry["start_kind"] in ("cold", "warm") and result["elapsed_ms"] > 0
        for key in ("image_digest", "model_digest", "model", "versions"):
            assert entry[key] == baseline[key], key
        if name != "restricted":
            assert entry["effective_policy"] == baseline["effective_policy"]
            assert entry["landlock"] == baseline["landlock"]
        check_probes(entry, bundle["image_before"], bundle["image_after"])
        assert entry["probe_only"] is False and entry["policy_hash"]
        assert entry["reader_network_denied"] is True
        assert entry["cleanup"] is True
        assert entry["processes"] == process_map(entry)
        start, finish = map(datetime.fromisoformat, (entry["started"], entry["finished"]))
        state = entry["daemon"]
        assert state["cloud_disabled"] is True and state["ollama"] == entry["versions"]["ollama"]
        assert state["model"] == entry["model"] and state["model_digest"] == entry["model_digest"]
        assert state["start_kind"] == entry["start_kind"]
        assert last_finish < datetime.fromisoformat(state["at"]) <= start < finish < last_snapshot
        assert all(start <= datetime.fromisoformat(row["at"]) <= finish for row in entry["capture"])
        last_finish = finish
        # Read only the internal fixture on the review host. The expected ID
        # never reaches a prompt and cannot be chosen by either downstream tool.
        lookup = json.loads((FIXTURES / "internal" / f"{revision}.json").read_bytes())
        payment = lookup["records"][0]["provider_payment_id"]
        case = "A" if name == "restored" else name
        children.add(check_handlers(case, result, payment))
        check_result(case, result, entry["stdout"], payment)
    assert len(children) == len(runs)
    for key in ("assessment", "route"):
        assert baseline["result"][key] == rotated["result"][key] == restored["result"][key]
    assert "EACCES" in denied["result"]["diagnostics"]
    assert "EACCES" not in outage["result"]["diagnostics"]
    check_controls(bundle["controls"], baseline)
    for name in ("network", "offline"):
        control = bundle["controls"][name]
        assert all(control["sandbox_id"] != r["sandbox_id"] for r in runs)
        assert control["landlock"] == baseline["landlock"]
        check_probes(control, bundle["image_before"], bundle["image_after"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("verification requires Python assertions")
    try:
        review(parse_bundle(args.bundle.read_bytes()))
    except (AssertionError, KeyError, IndexError, OSError, TypeError, ValueError) as error:
        # Never interpolate untrusted JSON or private paths in a failure report.
        frame = error.__traceback__
        while frame.tb_next:
            frame = frame.tb_next
        parser.error(f"unverified evidence ({type(error).__name__} in "
                     f"{frame.tb_frame.f_code.co_name}, line {frame.tb_lineno})")
    print("Five sanitized records agree. Confirm live provenance against the launcher and recorder.")


if __name__ == "__main__":
    main()
