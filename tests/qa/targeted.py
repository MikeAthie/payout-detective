"""CAP-01 targeted A–F regression. Never fills a slot in the blind campaign."""

import argparse
from collections import Counter
import json
from pathlib import Path

from openshell import qa_review as os_review
from . import audit, campaign as c, grader, live_capture, qa1

CASES = list("ABCDEF")
LIVE = ["r1-" + case for case in CASES]


def check_schedule(schedule):
    if schedule != {"offline": CASES, "live": live_capture.retest_slots(LIVE)}:
        raise ValueError("unexpected regression schedule")


def proof(attempt):
    rows = [r for r in attempt["rows"] if r["check"] == "common.attempt_id"]
    return rows[0]["status"] if len(rows) == 1 else "UNVERIFIED"


def freeze(base):
    plans = {s: c.read(base / s / "plan.json") for s in ("offline", "live")}
    check_schedule({s: p["slots"] for s, p in plans.items()})
    fixtures = c.hashes(base / "fixtures")
    for plan in plans.values():
        if (
            plan["build"].get("post_disclosure") != plan["slots"]
            or plan["build"]["fixtures"] != fixtures
        ):
            raise ValueError("regression inputs changed")
    if plans["offline"]["build"]["candidate"] != plans["live"]["build"]["candidate"]:
        raise ValueError("mixed revisions")
    files = ["fixtures/" + k for k in fixtures]
    files.extend(p.name for p in base.glob("requests*.jsonl"))
    if "requests.jsonl" not in files:
        raise ValueError("missing observations")
    return audit.freeze(base, files)


def check_controls(base, records):
    """Review only the actual probes and measured cases. No complete-suite grade."""
    require = os_review.require
    runs = audit.originals(records)
    plan = c.read(base / "live/plan.json")["build"]
    before = runs["before"]
    for name in ("before", "after"):
        inv = runs[name]
        live_capture.verify_inventory(inv, plan["image"], plan["fixtures"])
        require(inv["cleanup"] and inv["launcher_exit"] == 0)
    probe = runs["probes"]
    require(probe["launcher_exit"] == 0 and not probe["errors"])
    os_review.qa.check_series(probe["runs"])
    seen = set()
    for i, run in enumerate(probe["runs"]):
        require(run["probe_only"] and run["sandbox_id"] not in seen)
        seen.add(run["sandbox_id"])
        os_review.policy(run, i == 1)
        os_review.probe_inventory(run, before, i == 1)
    requests = live_capture.logs(base / "requests.jsonl")
    require(not audit.request_gaps([r["observation"] for r in records], requests))
    require(not live_capture.logs(base / "requests.errors.jsonl") and not audit.timing(records))
    for slot in LIVE:
        run = runs[slot]
        require(run["sandbox_id"] not in seen and run["case"] == c.schedule()[slot])
        seen.add(run["sandbox_id"])
        require(run["cleanup"] and run["launcher_exit"] == 0 and not run["errors"])
        require(not audit.leaks(run) and run["reader_network_denied"])
        require(run["model_digest"] == os_review.q.MODEL)
        require(all(r["digest"] == os_review.q.MODEL for r in run["capture"]))
        os_review.policy(run, False)
        os_review.probe_inventory(run, before, False)
        os_review.tool_inventory(run, False, runs["r1-A"]["capture"][0])
        os_review.check_open(run, run["case"], False)
    return {
        "requests": len(requests),
        "inventories": 2,
        "permission_probes": len(probe["runs"]),
        "distinct_sandboxes": len(seen),
        "checks": "PASS",
    }


def score(original, prior_digest, base, digest, key_path, answer_sha256):
    audit.validate(original, prior_digest)
    index = audit.validate(base, digest)
    key, received = qa1.load_key(key_path)
    if received != answer_sha256:
        raise ValueError("different answer file")
    if c.hashes(original / "fixtures") != c.hashes(base / "fixtures"):
        raise ValueError("different inputs")
    plans = {s: c.read(base / s / "plan.json") for s in ("offline", "live")}
    check_schedule({s: p["slots"] for s, p in plans.items()})
    main = plans["live"]["build"]
    if (
        main["candidate"] == c.read(original / "live/plan.json")["build"]["candidate"]
        or main.get("post_disclosure") != plans["live"]["slots"]
    ):
        raise ValueError("expected a separate regression build")
    entries = {row["case"]: row for row in key["cases"]}
    common = dict(key["common"], F_require=entries["F"]["expected"]["require"])
    mapping = c.read(base / "fixtures/internal/F.json")["records"][0]["provider_payment_id"]
    old = audit.rows(original, "live")
    controls = check_controls(base, audit.rows(base, "live"))
    attempts = []

    def adapter(record):
        if record["mode"] == "control":
            return {}, {}
        return qa1.project_attempt(record, entries, common, mapping)

    for stream, seal in index["streams"].items():
        for row in grader.grade_sealed(base / stream, seal, adapter, required_for=qa1.required):
            obs = c.read(base / stream / row["evidence"])["observation"]
            row.update(
                evidence=stream + "/" + row["evidence"],
                candidate=main["candidate"],
                exit=obs.get("exit"),
                stage=(obs.get("result") or {}).get("gathering"),
            )
            if row["mode"] == "control":
                if row["status"] == "UNVERIFIED":
                    row.update(rows=[], status=controls["checks"])
            else:
                row["attempt_id_check"] = proof(row)
                row["originals"] = [
                    "live/attempts/" + r["id"] + ".json" for r in old if r["case"] == row["case"]
                ]
                first = ((obs.get("result") or {}).get("handler_events") or [{}])[0]
                row["direct_capture"] = first.get("attempt_id")
                if row["mode"] == "offline":
                    actual = obs["wire"]["get_payout"]["records"][0]["attempt_id"]
                    if row["direct_capture"] != actual:
                        row.update(attempt_id_check="FAIL", status="FAIL")
            attempts.append(row)
    audit.validate(base, digest)
    return dict(
        phase="post-disclosure",
        defect="CAP-01",
        original_sha256=prior_digest,
        campaign_sha256=digest,
        answer_sha256=received,
        candidate=main["candidate"],
        image=main["image"],
        controls=controls,
        attempts=attempts,
        comparisons=dict(Counter(r["status"] for a in attempts for r in a["rows"])),
        attempt_id_checks=dict(
            Counter(a["attempt_id_check"] for a in attempts if a["mode"] != "control")
        ),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--original", type=Path)
    parser.add_argument("--prior-digest")
    parser.add_argument("--digest")
    parser.add_argument("--key", type=Path)
    parser.add_argument("--answer-sha256")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.freeze:
        print(freeze(args.base))
        return
    if not all(
        (args.output, args.original, args.digest, args.prior_digest, args.key, args.answer_sha256)
    ):
        parser.error("supply both seals, external key path and digest, and a fresh output file")
    if any(args.output.resolve().is_relative_to(p.resolve()) for p in (args.base, args.original)):
        parser.error("output must be outside both campaigns")
    result = score(
        args.original, args.prior_digest, args.base, args.digest, args.key, args.answer_sha256
    )
    c.save(args.output, result)
    print(json.dumps({k: v for k, v in result.items() if k != "attempts"}))


if __name__ == "__main__":
    main()
