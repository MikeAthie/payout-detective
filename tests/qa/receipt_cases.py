"""W2. Vary evidence from ingress without adding business expectations."""
from copy import deepcopy
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from .runner import run_case

CASES = {
    "receipt-base": ["S07-04", "S08-02", "S10-01"],
    "receipt-outage": ["S04-03", "S05-01", "S08-03", "S10-02"],
    "receipt-outage-reversed": ["S04-03", "S05-01", "S10-02"],
    "receipt-partial": ["S05-02", "S07-04", "S08-02", "S10-03"],
    "receipt-match": ["S07-04", "S08-02", "S10-03"],
    "receipt-gap": ["S05-02", "S07-04"],
    "receipt-empty": ["S05-04", "S07-04"],
    "receipt-unavailable": ["S05-04", "S07-04"],
    "receipt-repeat": ["S07-04", "S10-03"],
    "receipt-repeat-reversed": ["S07-04", "S10-03"],
    "receipt-emphasis": ["S10-01"],
}


def coverage_view(row):
    source = row.get("wire", {}).get("find_webhook_receipts") or {}
    assessment = (row.get("result") or {}).get("assessment") or {}
    return deepcopy({"source": source.get("coverage"),
                     "assessment": assessment.get("ingress_coverage")})


def _stage(kind, root, fixtures):
    revision = {
        "outage": "B", "outage-reversed": "B", "partial": "D",
        "match": "E", "repeat": "E", "repeat-reversed": "E",
    }.get(kind, "A")
    for source in ("internal", "provider", "ingress"):
        rel = Path(source) / f"{revision}.json"
        (root / source).mkdir(parents=True)
        copyfile(fixtures / rel, root / rel)
    file = root / "ingress" / f"{revision}.json"
    data = json.loads(file.read_bytes())
    if kind in ("empty", "unavailable"):
        data["records"].clear()
        if kind == "unavailable":
            data.update(available=False, intervals=[])
    elif kind == "gap":
        start, end = data["intervals"][0]
        data["intervals"] = [[start, "2026-12-16T08:59:00Z"], ["2026-12-16T09:01:00Z", end]]
    elif kind in ("repeat", "repeat-reversed"):
        # Two distinct deliveries of one event. Reverse physical order separately.
        data["records"].append(dict(data["records"][-1], ref="W3", receipt_id="rc_3",
                                    received_at="2026-12-16T09:02:00Z",
                                    observed_at="2026-12-16T09:02:00Z"))
        if kind == "repeat-reversed":
            data["records"].reverse()
    else:
        return revision
    file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    return revision


class _AlternateEmphasis:
    def explain(self, candidate, inputs):
        return candidate.model_copy(update={"emphasis": (inputs.assessment.findings[-1].id,)})


def capture(name, tmp_path, fixtures):
    if name not in CASES:
        raise KeyError(name)
    tmp_path.mkdir(parents=True, exist_ok=True)
    kind = name.removeprefix("receipt-")
    with TemporaryDirectory(dir=tmp_path) as stage:
        root = Path(stage)
        revision = _stage(kind, root / "sources", fixtures)
        row = run_case(revision, root / "trial", fixtures=root / "sources",
                       reverse=kind == "outage-reversed",
                       fault=_AlternateEmphasis() if kind == "emphasis" else None)
        row["coverage"] = coverage_view(row)
        row["subcase"] = name
    row["cleanup"] = row["cleanup"] and not root.exists()
    return row
