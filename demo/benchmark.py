"""Recalculate automated work and latency from the separate 20-run campaign."""
import json
from collections import Counter
from pathlib import Path
from statistics import median

DATA = Path(__file__).with_name("benchmark.json")
READS = Counter(("get_payout", "get_provider_history", "find_webhook_receipts"))
TRIAGE = {"A": "compare_delivery", "D": "inspect_coverage",
          "E": "trace_processing", "F": "compare_delivery"}


def load_rows():
    return json.loads(DATA.read_text(encoding="utf-8-sig"))


def summarize(rows):
    """Keep the two policy controls out of business-case throughput."""
    business = [f"r{i}-{case}" for i in (1, 2, 3) for case in "ABCDEF"]
    expected = set(business + ["restricted-A", "restored-A"])
    if len(rows) != len(expected) or {row["slot"] for row in rows} != expected:
        raise ValueError("Missing, repeated or unrecognized investigation")
    indexed = {row["slot"]: row for row in rows}
    for slot, row in indexed.items():
        case = slot[-1]
        denied = slot == "restricted-A"
        if denied:
            checks, route = ["manual_review"], "R02"
        elif case in TRIAGE:
            checks, route = ["verify_return", "verify_recredit", TRIAGE[case]], "R03"
        else:
            checks, route = ["recheck_provider"], "R04"
        if (type(row["elapsed_ms"]) is not int or row["elapsed_ms"] <= 0
                or row["start"] != ("cold" if slot == "r1-A" else "warm")
                or Counter(row["calls"]) != READS or row["calls"][0] != "get_payout"
                or row["mapped"] is not True or row["checks"] != checks
                or row["route"] != route or type(row["exit"]) is not int
                or row["exit"] != (3 if denied else 0)):
            raise ValueError(f"Invalid observation in {slot}")
    times = [indexed[slot]["elapsed_ms"] for slot in business]
    return {
        "cases": len({s[-1] for s in business}),
        "completed": len(business),
        "lookups": sum(len(indexed[s]["calls"]) for s in business),
        "checks": sum(len(indexed[s]["checks"]) for s in business),
        "first_ms": times[0],
        "median_ms": median(times),
        "min_ms": min(times),
        "max_ms": max(times),
        "warm_median_ms": median(r["elapsed_ms"] for r in rows if r["start"] == "warm"),
    }


if __name__ == "__main__":
    result = summarize(load_rows())
    print("Recorded OpenClaw campaign | six cases x three rounds")
    print("{completed} requests -> {lookups} reads -> {completed} notes -> {checks} assigned checks".format(**result))
    print("CLI median {median_ms:.1f} ms | range {min_ms} to {max_ms} ms".format(**result))
    print("19 warm runs including policy controls | median {warm_median_ms} ms".format(**result))
    print("Includes model wait. Excludes sandbox startup. Human time savings were not measured.")
