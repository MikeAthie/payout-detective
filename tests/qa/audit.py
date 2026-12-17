"""Seal offline and live streams together before any business expectations arrive."""
import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from openshell.qa_review import review
from . import campaign as c
from .live_capture import logs, reconcile_requests, bind, slots


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def originals(records):
    return {r["slot"]: r["observation"] for r in records if r["retry"] is None}


def identical(rows):
    observed = []
    for row in rows:
        result = row.get("result") or {}
        if not result.get("assessment") or not result.get("route"):
            return None
        observed.append((result["assessment"], result["route"]))
    return all(e == observed[0] for e in observed) if len(observed) > 1 else None


def request_gaps(records, rows):
    gaps = {k:v for k,v in reconcile_requests(records, rows).items() if v}
    for index, record in enumerate(records):
        if record.get("capture", []) != bind(record, rows):
            gaps.setdefault("mismatched", []).append(index)
    return gaps


def leaks(run):
    flags = set()
    events = (run.get("result") or {}).get("handler_events") or []
    mapped = events[0].get("resolved_id") if events else None
    expected = sha256(mapped.encode()).hexdigest() if mapped else None
    for entry in run.get("capture", []):
        refs = set(entry["evidence_refs"])
        if entry["private_marker"]:
            flags.add("private")
        if set(entry["mapping_hashes"]) - {expected}:
            flags.add("foreign_mapping")
        if entry.get("initial") and entry.get("phase") == "gather" and entry["mapping_hashes"]:
            flags.add("preload")
        if run["case"] == "B" and (refs & {"P1", "P2", "P3"} or entry["return_detail"]):
            flags.add("prior")
        if run["case"] == "C" and ("P3" in refs or entry["return_detail"] or any(
                ts > "2026-12-16T08:45:00Z" for ts in entry["evidence_times"])):
            flags.add("future")
    return sorted(flags)


def applicable(slot):
    """Narrow the original batch tags to evidence actually exercised by this slot."""
    control = {
        "before": ["OS-02","OS-04"], "after": ["OS-02","OS-04","OS-06"],
        "probes": ["OS-01","OS-02","OS-04","OS-06"],
        "network": ["OS-03","OS-06"], "offline": ["OS-03","OS-06"],
        "interrupt": ["OS-06"],
    }
    if slot in control:
        return control[slot]
    case = c.schedule()[slot]
    common = ["OS-01","OS-02","OS-03","OS-06","S02-01","S10-05"]
    extra = {
        "A": ["S01-01","S03-01","S07-04","S08-02","S10-01","OS-04"],
        "B": ["S01-01","S04-03","S05-01","S06-03","S07-03","S08-03","S10-02","OS-05"],
        "C": ["S06-04","S07-02","S08-03"],
        "D": ["S05-02","S06-04","S07-04","S08-02","S10-03"],
        "E": ["S07-04","S08-02","S10-03"],
        "F": ["S02-02","S03-02","S07-01"],
        "denied": ["OS-04","OS-05","S08-01"],
        "restored": ["OS-04","S03-01","S10-01"],
    }
    return sorted(common + extra[case])


def rotation(run, expected):
    events = (run.get("result") or {}).get("handler_events") or []
    calls = (run.get("result") or {}).get("safe_call_summary") or []
    dependent = [i for i in calls if i.get("tool") != "get_payout"]
    hashes = [r.get("mapping_hashes") for r in run.get("capture",[])]
    token = sha256(expected.encode()).hexdigest()
    return dict(
        from_staged_lookup=events[0].get("resolved_id") == expected if events else None,
        both_readers=({i.get("tool") for i in dependent} ==
                      {"get_provider_history", "find_webhook_receipts"}
                      and all(i.get("queried_id") == expected for i in dependent))
                     if len(dependent) == 2 else None,
        initially_hidden=hashes[0] == [] if hashes else None,
        observed_after_lookup=any(token in (r or []) for r in hashes[1:]) if len(hashes)>1 else None,
    )


def integrity(info):
    rows = info["attempts"]
    if any(r["flags"] or r["cleanup"] is False for r in rows):
        return "FAIL"
    if (not rows or any(info[k] for k in ("request_gaps","blocked","clock_issues",
                                        "missing_assignments","recorder_errors"))
            or any(not r["requests"] or not r["cleanup"] or r["seconds"] is None for r in rows)):
        return "UNVERIFIED"
    return "PASS"


def freeze(base, extra):
    supporting = {k:digest(base / k) for k in sorted(extra)}
    for stream in ("offline", "live"):
        c.reconcile(base / stream)
    streams = {}
    for stream in ("offline", "live"):
        path = base / stream
        manifest = path / "manifest.json"
        fingerprint = digest(manifest) if manifest.exists() else c.seal(path)
        c.verify(path, fingerprint)
        streams[stream] = fingerprint
    target = base / "sealed.json"
    c.save(target, dict(streams=streams, files=supporting, at=c.utc()))
    return digest(target)


def validate(base, fingerprint):
    base = Path(base)
    target = base / "sealed.json"
    if digest(target) != fingerprint:
        raise ValueError("wrong campaign seal")
    index = c.read(target)
    if set(index["streams"]) != {"live", "offline"}:
        raise ValueError("incomplete seal")
    if any(p.name not in index["files"] for p in base.glob("requests*.jsonl")):
        raise ValueError("unsealed recorder log")
    for stream, value in index["streams"].items():
        c.verify(base / stream, value)
    for name, value in index["files"].items():
        if digest(base / name) != value:
            raise ValueError("changed supporting evidence")
    return index


def rows(base, stream):
    return [c.read(base / stream / name) for name in c.reconcile(base / stream)[0]]


def timing(records):
    issues = []
    prior = None
    for record in sorted(records, key=lambda r:r["started"]):
        if record["mode"] != "live":
            continue
        row = record["observation"]
        try:
            state, start, end = map(datetime.fromisoformat,
                                     (row["daemon"]["at"],row["started"],row["finished"]))
            if not state <= start < end or (prior and prior >= state):
                issues.append(record["id"])
            prior = end
        except (KeyError, ValueError, TypeError):
            issues.append(record["id"])
    return issues


def summary(base):
    offline = rows(base, "offline")
    live = rows(base, "live")
    if set(originals(live)) != set(slots()):
        raise ValueError("unexpected live schedule")
    by_name = originals(live)
    runs = [by_name[k] for k in c.schedule()]
    requests = logs(base / "requests.jsonl")
    assigned = [r["observation"] for r in live]
    counts = Counter(r["status"] for r in offline)
    obs = {k:by_name[k] for k in c.schedule()}
    observed_ids = {i for r in offline for i in r["checks"]}
    observed_ids.update(i for slot in slots() for i in applicable(slot))
    return dict(
        offline=dict(planned=len(originals(offline)), attempts=len(offline), states=dict(counts)),
        live=dict(planned=len(runs), attempts=sum(r["mode"]=="live" for r in live),
                  controls=sum(r["mode"]=="control" for r in live),
                  launch_states=dict(Counter(r["status"] for r in live if r["mode"]=="live"))),
        missing_assignments=sorted(set(c.coverage())-observed_ids),
        blocked=[r["id"] for r in offline+live if r["status"]!="CAPTURED"],
        applicability={slot:applicable(slot) for slot in slots()},
        requests=len(requests), request_gaps=request_gaps(assigned, requests),
        clock_issues=timing(live), recorder_errors=len(logs(base / "requests.errors.jsonl")),
        attempts=[dict(id=k, requests=len(row.get("capture", [])),
                       seconds=(row.get("result") or {}).get("elapsed_ms", 0)/1000
                       if (row.get("result") or {}).get("elapsed_ms") is not None else None,
                       start=row.get("daemon",{}).get("start_kind"),
                       cleanup=row.get("cleanup"), flags=leaks(row))
                  for k,row in obs.items()],
    )


def controls(base, seal):
    validate(base, seal)
    selected = originals(rows(base, "live"))
    ordered = [selected[k] for k in c.schedule()]
    controls = {k:selected[k] for k in ("network", "offline", "interrupt", "probes")}
    checked = review(ordered,selected["before"],selected["after"],controls)
    checked["repeat_agreement"] = {
        case: identical([selected[f"r{i}-{case}"] for i in range(1,4)]) for case in "ABCDEF"
    }
    checked["restored_A_agreement"] = identical([ordered[0],ordered[-1]])
    checked["rotated_agreement"] = identical([ordered[0],ordered[5]])
    mapping = c.read(base/"fixtures/internal/F.json")["records"][0]["provider_payment_id"]
    checked["rotation"] = {slot:rotation(selected[slot],mapping) for slot in c.schedule()
                           if slot.endswith("-F")}
    checked["capture_integrity"] = integrity(c.read(base / "coverage.json"))
    checked["campaign_sha256"] = seal
    checked["business_grading"] = "UNVERIFIED"
    return checked


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("--verify")
    parser.add_argument("--seal", action="store_true")
    args = parser.parse_args()
    base = args.base
    if args.verify:
        validate(base, args.verify)
        print("Verified", args.verify)
        return
    info = summary(base)
    info["integrity"] = integrity(info)
    print({k:v for k,v in info.items() if k not in {"attempts","applicability","blocked"}})
    print("blocked", info["blocked"])
    print("flags", [r["id"] for r in info["attempts"] if r["flags"]])
    if args.seal:
        extra = ["coverage.json", "build.json"]
        extra.extend(p.name for p in base.glob("requests*.jsonl"))
        extra.extend("fixtures/"+k for k in c.hashes(base/"fixtures"))
        for name in extra[1:]:
            digest(base / name)
        for stream in ("live", "offline"):
            if c.hashes(base/"fixtures") != c.read(base/stream/"plan.json")["build"]["fixtures"]:
                raise ValueError("staged inputs changed")
        coverage_path = base / "coverage.json"
        if not coverage_path.exists():
            c.save(coverage_path, info)
        elif c.read(coverage_path) != info:
            raise ValueError("observations changed after preparing coverage")
        fingerprint = freeze(base, extra)
        print("Campaign SHA-256", fingerprint, flush=True)
        report = controls(base, fingerprint)
        c.save(base / "controls.json", report)
        print(report)


if __name__ == "__main__":
    main()
