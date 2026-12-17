"""Check the controls, source deltas and stable comparisons without a business key."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from tests.qa.campaign import OWNERS, UNSAFE, hashes
from tests.qa.time_cases import CASES, capture, fingerprints

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    root = tmp_path_factory.mktemp("chronology")
    before = hashes(FIXTURES)
    values = {name[5:]: capture(name, root, FIXTURES) for name in CASES}
    assert hashes(FIXTURES) == before
    assert not list(root.iterdir())
    return values


def test_exact_assignment():
    assert set().union(*CASES.values()) == set(OWNERS["P05"].split())
    assert all(key.startswith("time-") and checks for key, checks in CASES.items())


def test_private_round_trip(samples):
    assert len({v["result"]["run_id"] for v in samples.values()}) == len(samples)
    for name, row in samples.items():
        assert row["cleanup"] and row["child_stopped"], name
        assert row["hashes_after"] == row["hashes_before"], name
        assert not UNSAFE.search(json.dumps(row)), name
        assert not row["private_leak"] and not row["marker_leak"], name
        assert row["fingerprints"]["assessment"] and row["fingerprints"]["route"], name


def provider(samples, name):
    return samples[name]["wire"]["get_provider_history"]


def ingress(samples, name):
    return samples[name]["wire"]["find_webhook_receipts"]


def test_one_delta_at_a_time(samples):
    original = provider(samples, "baseline")["records"][-1]
    altered = provider(samples, "detail")["records"][-1]
    assert original["statusDetails"] != altered["statusDetails"]
    assert original == dict(altered, statusDetails=original["statusDetails"])
    assert provider(samples, "no-occurrence")["records"][-1]["occurred_at"] is None


def test_event_vs_observation_cutoff(samples):
    exact = provider(samples, "exact")
    assert exact["records"][-1]["occurred_at"] == exact["as_of"] == "2026-12-16T09:00:00Z"
    early, late, boundary = (provider(samples, n) for n in
                             ("early-observation", "late-hidden", "late-visible"))
    assert early["as_of"] == late["as_of"] == "2026-12-16T09:05:00Z"
    assert early["records"][:-1] == late["records"]
    assert boundary["records"][-1]["observed_at"] == boundary["as_of"] == "2026-12-16T09:12:00Z"
    assert boundary["records"][-1]["occurred_at"] == early["records"][-1]["occurred_at"]
    for name in ("early-observation", "late-hidden", "late-visible", "before-failure", "cutoff-c"):
        row = samples[name]
        assert {v["as_of"] for v in row["wire"].values()} == {row["result"]["as_of"]}
    assert provider(samples, "cutoff-c")["as_of"] == "2026-12-16T08:45:00Z"
    assert provider(samples, "before-failure")["as_of"] == "2026-12-14T10:05:00Z"


def test_conflict_inputs(samples):
    for kind in ("tie", "sequence"):
        records = provider(samples, kind)["records"]
        assert len(records) == 4 and records[-2]["occurred_at"] == records[-1]["occurred_at"]
        assert records[-2]["event_id"] != records[-1]["event_id"]
        assert records[-2]["status"] != records[-1]["status"]
        assert list(reversed(records)) == provider(samples, kind + "-reverse")["records"]
        assert samples[kind]["fingerprints"] == samples[kind + "-reverse"]["fingerprints"]
    assert all("sequence" not in r for r in provider(samples, "tie")["records"])
    assert [r["sequence"] for r in provider(samples, "sequence")["records"][-2:]] == [4, 3]


def test_history_and_receipt_inputs(samples):
    partial = ingress(samples, "partial-log")
    assert partial["coverage"]["completeness"] == "partial"
    receipt = partial["records"][-1]
    assert receipt["ref"] == "W2" and receipt["receipt_id"] == "rc_2"
    assert receipt["received_at"] <= partial["coverage"]["covered"][1]
    assert provider(samples, "partial-provider")["coverage"]["completeness"] == "partial"
    assert provider(samples, "partial-provider")["records"] == provider(samples, "baseline")["records"]
    assert provider(samples, "empty")["records"] == provider(samples, "no-match")["records"] == []
    assert provider(samples, "empty")["outcome"] != provider(samples, "no-match")["outcome"]
    assert provider(samples, "outage") == provider(samples, "outage-receipt")
    assert ingress(samples, "outage-receipt")["records"] == partial["records"]


def test_determinism_and_falsification(samples):
    base = samples["baseline"]
    ordered = provider(samples, "baseline")["records"]
    assert provider(samples, "shuffled")["records"] == list(reversed(ordered))
    assert len(provider(samples, "duplicate")["records"]) > len(ordered)
    for name in ("shuffled", "duplicate", "emphasis"):
        assert samples[name]["fingerprints"] == base["fingerprints"]
    assert samples["emphasis"]["result"]["explanation"] != base["result"]["explanation"]
    assert samples["policy"]["fingerprints"]["assessment"] == base["fingerprints"]["assessment"]
    assert samples["policy"]["fingerprints"]["route"] != base["fingerprints"]["route"]
    for name in ("policy", "emphasis"):
        assert samples[name]["wire"] == base["wire"]
    for key, field, altered in (("timeline", "at", "2026-12-14T10:00:01Z"),
                                ("findings", "refs", [])):
        copy = deepcopy(base["result"])
        copy["assessment"][key][0][field] = altered
        assert fingerprints(copy)["assessment"] != base["fingerprints"]["assessment"]
    assert fingerprints({}) == {"assessment": None, "route": None}
