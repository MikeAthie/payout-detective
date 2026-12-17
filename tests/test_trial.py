"""The optional offline review trial uses the same evidence on both sides."""

import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "demo" / "trial.html"


def test_trial_is_standalone_private_and_discloses_scope():
    text = PAGE.read_text(encoding="utf-8")
    for marker in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket",
                   "localStorage", "sessionStorage", "https://", "http://", "<form"):
        assert marker not in text
    for disclosure in ("synthetic", "practice", "model wait", "precomputed", "results"):
        assert disclosure in text.lower()
    assert "connect-src 'none'" in text
    assert "performance.now()" in text


def test_trial_covers_every_source_and_expected_engineering_check():
    text = PAGE.read_text(encoding="utf-8")
    raw = re.search(r'<script type="application/json" id="cases">(.*?)</script>', text, re.S)
    data = json.loads(raw.group(1))
    expected = {
        "A": ("delivery", "Compare delivery attempts with ingress. [P3, WQ1]"),
        "D": ("coverage", "Inspect log coverage. [P3, WQ1]"),
        "E": ("processing", "Trace processing. [W2]"),
    }
    assert data.keys() == expected.keys()
    assert "unverified" in data["D"]["finding"]
    assert "No matching return receipt" in data["A"]["finding"]
    assert "Processing remains unverified" in data["E"]["finding"]
    for case, (action, label) in expected.items():
        row = data[case]
        assert row["answer"] == action
        assert row["check"] == label
        for source in ("internal", "provider", "ingress"):
            path = ROOT / "fixtures" / source / f"{case}.json"
            original = json.loads(path.read_bytes())
            assert row[source] == original
        assert row["provider"]["records"][-1]["statusDetails"] == "payment_returned"
        assert row["ingress"]["records"][0]["event_id"] == "ev_1"
        assert (len(row["ingress"]["records"]) == 2) == (case == "E")
        assert (row["ingress"]["intervals"][0][1] < "2026-12-16T09:00:00Z") == (case == "D")
