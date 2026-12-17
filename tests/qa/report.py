"""P11 comparison and reporting. Only the caller's adapter knows the key format."""
from collections import Counter
from html import escape
import json
from pathlib import Path
import re
from statistics import median

from . import audit, campaign as c, grader
from .live_capture import slots as live_slots


def _status(statuses):
    statuses = set(statuses)
    if "FAIL" in statuses:
        return "FAIL"
    return "PASS" if statuses == {"PASS"} else "UNVERIFIED"


def _metadata(row, record, stream, build, index):
    obs = record["observation"]
    result = obs.get("result") or {}
    ms = result.get("elapsed_ms")
    match = re.fullmatch(r"r([0-9]+)-.+", row["slot"])
    if stream == "live":
        row["checks"] = audit.applicable(row["slot"])
    row.update(
        stream=stream, candidate=build.get("candidate"),
        evidence=f"{stream}/{row['evidence']}",
        owners=sorted({index[k]["owner"] for k in row["checks"] if k in index}),
        command=record["metadata"].get("command"), started=record["started"],
        finished=record["finished"], round=int(match[1]) if match else None,
        seconds=ms / 1000 if ms is not None else obs.get("elapsed_seconds"),
        start_kind=(obs.get("daemon") or {}).get("start_kind"),
        stage=obs.get("stage") or result.get("gathering"),
        explanation_status=result.get("explanation_status"), exit=obs.get("exit"),
        reason=obs.get("blocked_reason") or obs.get("failure") or obs.get("reason"),
    )
    for check in row["checks"]:
        if check in index:
            index[check]["attempts"].append(f"{stream}/{row['id']}")


def _issues(rows, checks, coverage, index, required_offline, key_digest):
    issues = []

    def note(reason, details, status="UNVERIFIED"):
        issues.append({"status": status, "reason": reason, "details": details})

    if not key_digest:
        note("Missing answer file digest", None)
    if not required_offline:
        note("Missing offline schedule", None)
    expected = {"live": set(live_slots()), "offline": set(required_offline or ())}
    if checks.get("capture_integrity") != "PASS":
        note("Capture integrity", checks.get("capture_integrity"),
             _status([checks.get("capture_integrity")]))
    rotation = checks.get("rotation", {})
    fields = ("from_staged_lookup", "both_readers", "initially_hidden", "observed_after_lookup")
    for slot in sorted(set(rotation) | {k for k, case in c.schedule().items() if case == "F"}):
        values = rotation.get(slot, {})
        for field in fields:
            if values.get(field) is not True:
                note("Rotated identity", [slot, field], "FAIL" if values.get(field) is False else "UNVERIFIED")
    for stream, slots in expected.items():
        actual = {x["slot"] for x in rows if x["stream"] == stream and not x["retry"]}
        if slots - actual:
            note(f"Missing {stream} cases", sorted(slots - actual))
    for key, item in index.items():
        if not item["attempts"]:
            note("Unassigned criterion", key)
        if key.startswith("OS-") and checks.get("checks", {}).get(key) != "PASS":
            note("OpenShell check", key, _status([checks.get("checks", {}).get(key)]))
    for key in ("missing_assignments", "request_gaps", "clock_issues", "recorder_errors"):
        if key not in coverage or coverage[key]:
            note(key, coverage.get(key))
    measured = coverage.get("attempts", [])
    if Counter(x["id"] for x in measured) != Counter(c.schedule().keys()):
        note("Incomplete live coverage", [x["id"] for x in measured])
    for item in measured:
        if item.get("flags"):
            note("Evidence leak", item, "FAIL")
        if "flags" not in item or not item.get("requests"):
            note("Incomplete request evidence", item["id"])
    repeats = checks.get("repeat_agreement", {})
    for case in sorted({v for k, v in c.schedule().items() if re.match(r"r\d+-", k)}):
        if repeats.get(case) is not True:
            note("Repeat agreement", case, "FAIL" if repeats.get(case) is False else "UNVERIFIED")
    for name in ("restored_A_agreement", "rotated_agreement"):
        if checks.get(name) is not True:
            note(name, checks.get(name), "FAIL" if checks.get(name) is False else "UNVERIFIED")
    return issues


def _demo(attempts, issues):
    """Only the scheduled original investigations can establish demo readiness."""
    required = {"A", "B", "F", "denied", "restored"}
    cases = {}
    for case in sorted(required):
        rows = [r for r in attempts if r["mode"] == "live" and r["case"] == case and not r["retry"]]
        if rows:
            cases[case] = _status(r["status"] for r in rows)
    status = [cases.get(key) for key in required]
    status.extend(i["status"] for i in issues)
    status.extend(r["status"] for r in attempts if r["mode"] == "control")
    return {"status": _status(status), "cases": cases}


def build(base, digest, adapter, *, key_digest=None, required_offline=None, required_for=None):
    """The caller supplies a lazy adapter. Verify all inputs before making its first call."""
    base = Path(base)
    sealed = audit.validate(base, digest)
    if set(sealed["streams"]) != {"offline", "live"}:
        raise ValueError("incomplete campaign")
    if key_digest is not None and not re.fullmatch("[a-f0-9]{64}", key_digest):
        raise ValueError("invalid answer file digest")
    if "coverage.json" not in sealed["files"]:
        raise ValueError("missing authenticated coverage")
    controls = audit.controls(base, digest)
    controls.pop("business_grading", None)
    coverage = c.read(base / "coverage.json")
    index = {k: {**v, "attempts": []} for k, v in c.coverage().items()}
    attempts, builds = [], {}

    def project(record):
        return ({}, {}) if record["mode"] == "control" else adapter(record)

    options = {}
    if required_for:
        options["required_for"] = lambda r: () if r["mode"] == "control" else required_for(r)
    for stream, fingerprint in sealed["streams"].items():
        root = base / stream
        builds[stream] = c.read(root / "plan.json")["build"]
        for row in grader.grade_sealed(root, fingerprint, project, **options):
            record = c.read(root / row["evidence"])
            _metadata(row, record, stream, builds[stream], index)
            obs = record["observation"]
            if record["status"] == "CAPTURED":
                if row["mode"] == "control":
                    statuses = controls.get("checks", {})
                    row["status"] = _status(statuses.get(k) for k in row["checks"] if k.startswith("OS-"))
                elif not row["rows"]:
                    row["reason"] = "Missing comparison fields"
                flags = [k for k in ("write_attempt", "private_leak", "marker_leak") if obs.get(k)]
                flags += [k for k in ("cleanup", "child_stopped") if obs.get(k) is False]
                if obs.get("hashes_before") != obs.get("hashes_after"):
                    flags.append("fixture_hashes")
                if flags:
                    row.update(status="FAIL", reason="Safety checks failed", safety_issues=flags)
            attempts.append(row)

    audit.validate(base, digest)
    issues = _issues(attempts, controls, coverage, index, required_offline, key_digest)
    totals = {}
    for mode in ("live", "offline", "control"):
        totals[mode] = dict(Counter(x["status"] for x in attempts if x["mode"] == mode))
    timings = {}
    for kind in ("cold", "warm"):
        seconds = [x["seconds"] for x in attempts if x["mode"] == "live" and not x["retry"]
                   and x["start_kind"] == kind and x["seconds"] is not None]
        timings[kind] = {"count": len(seconds), "median_seconds": median(seconds) if seconds else None}
    return {"status": _status(x["status"] for x in attempts + issues),
            "campaign_sha256": digest, "answer_sha256": key_digest, "builds": builds,
            "attempts": attempts, "totals": totals, "timings": timings, "controls": controls,
            "issues": issues, "index": index, "demo": _demo(attempts, issues)}


def _cell(value):
    if value is None:
        return "—"
    if not isinstance(value, str):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return "<code>" + escape(" ".join(value.splitlines())).replace("|", "&#124;") + "</code>"


def markdown(data):
    lines = ["# Payout Detective QA", "", f"**{data['status']}** for the measured campaign.",
             "", f"Campaign SHA-256 {_cell(data['campaign_sha256'])}",
             "", f"Answer file SHA-256 {_cell(data['answer_sha256'])}",
             "", "The totals include retries. Each original result remains visible. "
             "An acceptance ID links to relevant evidence. It does not certify that service.",
             "", "| Mode | Pass | Fail | Unverified | Blocked | Not run |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for mode, counts in data["totals"].items():
        lines.append("| " + mode + " | " + " | ".join(str(counts.get(k, 0))
                     for k in ("PASS","FAIL","UNVERIFIED","BLOCKED","NOT RUN")) + " |")
    lines += ["", "## Demo scenarios", "",
              f"**{data['demo']['status']}** · Original live A, B and F plus restricted and restored A.",
              "", _cell(data["demo"]["cases"])]
    lines += ["", "## Live CLI time", "", "Original investigations only. Times include model wait.", ""]
    for kind, t in data["timings"].items():
        lines.append(f"- {kind.title()} starts · {t['count']} recorded · median seconds {_cell(t['median_seconds'])}")
    lines += ["", "## Controls and coverage", ""]
    for check, status in data["controls"].get("checks", {}).items():
        lines.append(f"- {_cell(check)} · {_cell(status)}")
    for key in ("capture_integrity", "repeat_agreement", "rotated_agreement", "restored_A_agreement"):
        lines.append(f"- {key.replace('_',' ').capitalize()} · {_cell(data['controls'].get(key))}")
    for issue in data["controls"].get("issues", []) + data["issues"]:
        lines.append(f"- {_cell(issue)}")
    lines += ["", "## Discrepancies", ""]
    for row in data["attempts"]:
        if row["status"] == "PASS":
            continue
        lines += [f"### {_cell(row['id'])} · {row['status']}", "",
                  f"Stage {_cell(row['stage'])} · Exit {_cell(row['exit'])} · Reason {_cell(row['reason'])}",
                  "", f"Reproduce with {_cell(row['command'])}", ""]
        if row.get("safety_issues"):
            lines.append(f"Safety failures · {_cell(row['safety_issues'])}")
        for diff in row["rows"]:
            if diff["status"] != "PASS":
                lines.append(f"- {_cell(diff['check'])} · {diff['status']} · {_cell(diff['reason'])}"
                             f" · Expected {_cell(diff['expected'])} · Observed {_cell(diff['actual'])}")
        lines.append("")
    lines += ["## All attempts", "", "Evidence paths are relative to the sealed campaign.", "",
              "| Attempt | Case | Mode | Result | Build | Seconds | Owners | Check IDs | Retry of | Evidence |",
              "| --- | --- | --- | --- | --- | ---: | --- | --- | --- | --- |"]
    for row in data["attempts"]:
        values = (row["id"], row["case"], row["mode"], row["status"], row["candidate"],
                  row["seconds"], ", ".join(row["owners"]), ", ".join(row["checks"]),
                  row["retry"], row["evidence"])
        lines.append("| " + " | ".join(map(_cell, values)) + " |")
    return "\n".join(lines) + "\n"


def write(base, output, data):
    """Create a fresh sibling report directory. Never modify the source observations."""
    output = Path(output).resolve()
    if output.is_relative_to(Path(base).resolve()):
        raise ValueError("comparison must stay outside the campaign")
    audit.validate(base, data["campaign_sha256"])
    if c.UNSAFE.search(json.dumps(data, ensure_ascii=False, allow_nan=False)):
        raise ValueError("private data in report")
    text = markdown(data)
    output.mkdir(parents=True)
    c.save(output / "comparison.json", data)
    (output / "summary.md").write_text(text, encoding="utf-8")
