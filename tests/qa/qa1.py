"""Read the user's independent QA-1 projections only after a verified campaign seal."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

from . import audit, campaign, report

# These are input classifications, independent of recorded outcomes.
NEGATIVE_A = {
    "owner",
    "disposition",
    "drop",
    "duplicate-check",
    "resend",
    "refund",
    "paid",
    "funds",
    "irrelevant",
    "stale",
    "prior-link",
    "a-delay",
    "duplicate-key",
    "repeat-finding",
    "unknown-finding",
    "extra",
    "prose",
    "tool",
    "wrong-finding",
    "incomplete",
    "wrong-link-type",
}
SAME_INPUT = {
    "reverse-A": "A",
    "g-valid": "A",
    "g-reverse-links": "A",
    "g-emphasis": "A",
    "g-render": "A",
    "g-a-none": "A",
    "g-a-missed": "A",
    "g-d-none": "D",
    "g-e-none": "E",
    "g-e-delay": "E",
    "time-baseline": "A",
    "time-cutoff-c": "C",
    "time-outage": "B",
    "time-emphasis": "A",
    "receipt-base": "A",
    "receipt-outage": "B",
    "receipt-outage-reversed": "B",
    "receipt-match": "E",
    "receipt-partial": "D",
    "receipt-emphasis": "A",
    "adm-forward": "A",
    "adm-reverse": "A",
    "adm-partial": "D",
    "fault-isolation": "B",
}
BASE_FIELDS = ("gathering", "explanation_status", "exit_code", "assessment", "route")
READERS = {
    "get_payout": ("internal_query_ref", "internal_record_refs"),
    "get_provider_history": ("provider_query_ref", "provider_event_refs"),
    "find_webhook_receipts": ("ingress_query_ref", "ingress_record_refs"),
}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate expectation property")
    return obj


def load_key(path):
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            (entry,) = [m for m in archive.infolist() if m.filename == "qa/Expected-Results.json"]
            if entry.file_size > 10_000_000:
                raise ValueError("oversized expectation data")
            data = archive.read(entry)
    else:
        data = path.read_bytes()
    key = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
    if key.get("schema_version") != "qa-1" or not isinstance(key.get("cases"), list):
        raise ValueError("unknown expectations format")
    names = [entry["case"] for entry in key["cases"]]
    if len(names) != len(set(names)):
        raise ValueError("duplicate expectations for a case")
    return key, sha256(data).hexdigest()


def classify(record):
    name, case = record["slot"], record["case"]
    if name == case and case in (*"ABCDEF", "H1", "H2"):
        return case
    if name in campaign.schedule() and case in tuple("ABCDEF"):
        return case
    if name.startswith("g-") and name[2:] in NEGATIVE_A:
        return "G"
    return SAME_INPUT.get(name)


def expectation(entries, label):
    spec = entries.get(label, {})
    raw = spec.get("expected", {})
    if "same_as" in raw:
        spec = entries.get(raw["same_as"], {})
        raw = spec.get("expected", {})
    expected = deepcopy(raw)
    if "cutoff" in spec:
        expected["cutoff"] = spec["cutoff"]
    for section in ("assessment", "route"):
        parent = raw.get(f"preserve_{section}_from")
        if parent:
            baseline = entries.get(parent, {})
            source = baseline.get("expected", {})
            if section in source:
                expected[section] = deepcopy(source[section])
            if "cutoff" in baseline:
                expected["cutoff"] = baseline["cutoff"]
            if section == "assessment":
                for field in ("coverage", *(key for names in READERS.values() for key in names)):
                    if field in source:
                        expected[field] = deepcopy(source[field])
    return expected


def _refs(values):
    # Preserve duplicates so that an extra occurrence cannot disappear.
    return sorted(values) if isinstance(values, list) else values


def _finding(row):
    output = {k: v for k, v in row.items() if k != "id"}
    if "refs" in output:
        output["refs"] = _refs(output["refs"])
    return output


def structured(expected, observation):
    result = observation.get("result") or {}
    want, got = {}, {}
    for key in ("gathering", "explanation_status", "exit_code"):
        if key in expected:
            want[key] = expected[key]
        if key in result:
            got[key] = result[key]
    if "exit_code" in expected:
        want["process_exit"] = expected["exit_code"]
        if "exit" in observation:
            got["process_exit"] = observation["exit"]
    if "cutoff" in expected:
        want["cutoff"] = expected["cutoff"]
        if "as_of" in result:
            got["cutoff"] = result["as_of"]
    if "route" in expected:
        want["route"] = expected["route"]
    if "route" in result:
        route = got["route"] = deepcopy(result["route"])
        if route and route.get("disposition") == "keep_open":
            route["disposition"] = "open"
    if "assessment" in expected:
        assessment = want["assessment"] = deepcopy(expected["assessment"])
        if isinstance(assessment, dict) and "findings" in assessment:
            assessment["findings"] = {k: _finding(v) for k, v in assessment["findings"].items()}
            want["finding_ids"] = sorted(assessment["findings"])
    if "assessment" in result:
        actual = result["assessment"]
        if actual is None:
            got["assessment"] = None
        else:
            projection = got["assessment"] = {}
            if "findings" in actual:
                got["finding_ids"] = sorted(f["id"] for f in actual["findings"])
                projection["findings"] = {f["id"]: _finding(f) for f in actual["findings"]}
            if "timeline" in actual:
                projection["dated_record_refs_in_order"] = [
                    row.get("ref") for row in actual["timeline"]
                ]
    if "coverage" in expected:
        want["coverage"] = expected["coverage"]
        cov = (result.get("assessment") or {}).get("ingress_coverage") or {}
        got["coverage"] = {k: cov[k] for k in ("completeness",) if k in cov}
        for period in ("requested", "covered"):
            for suffix, instant in zip(("start", "end"), cov.get(period, ())):
                got["coverage"][period + "_" + suffix] = instant
    calls = result.get("safe_call_summary", [])
    for tool, (query, records) in READERS.items():
        if query not in expected and records not in expected:
            continue
        if query in expected:
            want[query] = expected[query]
        if records in expected:
            want[records] = _refs(expected[records])
        matching = [row for row in calls if row["tool"] == tool]
        if len(matching) == 1 and matching[0].get("refs"):
            head, *tail = matching[0]["refs"]
            got[query], got[records] = head, _refs(tail)
        want["count." + tool], got["count." + tool] = 1, len(matching)
    if "allowed_hypotheses" in expected:
        want["hypothesis_allowed"] = True
        value = (result.get("explanation") or {}).get("hypothesis")
        if value is not None:
            got["hypothesis_allowed"] = value in expected["allowed_hypotheses"]
    for section in ("assessment", "route"):
        if f"preserve_{section}_from" in expected:
            want["unchanged." + section] = True
            before = (observation.get("before_explanation") or {}).get(section)
            after = (observation.get("after_explanation") or {}).get(section)
            if before and after:
                got["unchanged." + section] = before == after
    if "warning" in expected:
        want["warning"] = expected["warning"]
        if "warnings" in observation:
            status = expected.get("explanation_status")
            prefix = f"Warning - Explanation {status}." if status else "Warning - Explanation "
            got["warning"] = any(line.startswith(prefix) for line in observation["warnings"])
    if "raw_model_text_visible" in expected:
        want["raw_model_text_visible"] = expected["raw_model_text_visible"]
        if "marker_leak" in observation and "private_leak" in observation:
            got["raw_model_text_visible"] = bool(
                observation["marker_leak"] or observation["private_leak"]
            )
    return want, got


def required(record):
    label = classify(record)
    if not label:
        return ("business_expectation",)
    fields = list(BASE_FIELDS)
    if label in tuple("ABCDEF"):
        fields.extend(["coverage", "cutoff", "hypothesis_allowed"])
        for names in READERS.values():
            fields.extend(names)
    if label in ("G", "H2"):
        fields.extend(
            ["warning", "raw_model_text_visible", "unchanged.assessment", "unchanged.route"]
        )
    return fields


def project_attempt(record, entries, common, mapping):
    from .common_projection import project_common
    from .consistency import project_consistency
    from .notes_projection import project_note
    from .safety_projection import project_safety

    label = classify(record)
    keyed = label is not None and label in entries
    want, got = project_safety(record, common, keyed=keyed)
    if not keyed:
        got["business_expectation"] = record["slot"]
        return want, got
    expected = expectation(entries, label)
    observation = record["observation"]
    attributed = dict(record, case=label)
    for a, b in (
        structured(expected, observation),
        project_common(attributed, common, mapping),
        project_consistency(attributed),
        project_note(label, expected, observation),
    ):
        if set(want) & set(a) or set(got) & set(b):
            raise ValueError("overlapping check names")
        want.update(a)
        got.update(b)
    return want, got


def evaluate(base, fingerprint, key_path):
    from .offline_capture import suite

    audit.validate(base, fingerprint)
    key, key_digest = load_key(key_path)
    entries = {entry["case"]: entry for entry in key["cases"]}
    common = dict(key.get("common", {}))
    common["F_require"] = entries.get("F", {}).get("expected", {}).get("require", [])
    mapping = campaign.read(base / "fixtures/internal/F.json")["records"][0]["provider_payment_id"]

    def adapter(record):
        return project_attempt(record, entries, common, mapping)

    data = report.build(
        base,
        fingerprint,
        adapter,
        key_digest=key_digest,
        required_offline=suite().keys(),
        required_for=required,
    )
    for row in data["attempts"]:
        row["key_case"] = classify(row)
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("digest")
    parser.add_argument("key", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = evaluate(args.base, args.digest, args.key)
    report.write(args.base, args.output, data)
    print(data["status"], data["totals"], data["answer_sha256"])


if __name__ == "__main__":
    main()
