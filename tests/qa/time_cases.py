"""P05. Capture time, conflict and policy variants without any expected outcomes."""

from contextlib import ExitStack
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

from payout_detective import cli
from payout_detective.domain import routing
from tests.qa.runner import run_case

CASES = {
    "time-baseline": ["S04-01", "S07-01", "S08-04"],
    "time-detail": ["S04-01", "S07-05"],
    "time-exact": ["S04-02"],
    "time-early-observation": ["S04-02"],
    "time-late-hidden": ["S04-02"],
    "time-late-visible": ["S04-02"],
    "time-no-occurrence": ["S04-02"],
    "time-tie": ["S04-05", "S07-05"],
    "time-tie-reverse": ["S04-05", "S07-05"],
    "time-sequence": ["S04-05", "S07-05"],
    "time-sequence-reverse": ["S04-05", "S07-05"],
    "time-partial-log": ["S05-03"],
    "time-shuffled": ["S07-01"],
    "time-duplicate": ["S07-01"],
    "time-cutoff-c": ["S07-02"],
    "time-before-failure": ["S07-02"],
    "time-partial-provider": ["S07-02"],
    "time-empty": ["S07-02"],
    "time-no-match": ["S07-02"],
    "time-outage": ["S07-03"],
    "time-outage-receipt": ["S07-03"],
    "time-policy": ["S08-04"],
    "time-emphasis": ["S08-04"],
}

_CUTOFF = {
    "exact": "2026-12-16T09:00:00Z",
    "early-observation": "2026-12-16T09:05:00Z",
    "late-hidden": "2026-12-16T09:05:00Z",
    "late-visible": "2026-12-16T09:12:00Z",
    "before-failure": "2026-12-14T10:05:00Z",
}


def fingerprints(result):
    """Bind all projected assessment and route fields, keeping order and nulls."""
    def digest(value):
        if value is None:
            return None
        data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return sha256(data.encode()).hexdigest()

    return {field: digest((result or {}).get(field)) for field in ("assessment", "route")}


def _history(data, kind):
    rows = data["records"]
    if kind == "detail":
        rows[-1]["statusDetails"] = "customer_request"
    elif kind in ("late-hidden", "late-visible"):
        rows[-1]["observed_at"] = "2026-12-16T09:12:00Z"
    elif kind == "no-occurrence":
        rows[-1]["occurred_at"] = None
    elif kind.startswith(("tie", "sequence")):
        rows.append(dict(rows[-1], ref="P4", event_id="ev_4", status="failed", statusDetails=None))
        if kind.startswith("sequence"):
            rows[-2]["sequence"], rows[-1]["sequence"] = 4, 3
        if kind.endswith("-reverse"):
            rows.reverse()
    elif kind == "shuffled":
        rows.reverse()
    elif kind == "duplicate":
        rows.extend(rows[:])
    elif kind == "partial-provider":
        data["intervals"][0][1] = "2026-12-16T09:30:00Z"
    elif kind == "empty":
        rows.clear()
    elif kind == "no-match":
        data["attempt_id"] = "a_other"


def _stage(kind, fixtures, destination):
    """Arrange synthetic files before launch. Only handlers see files during a trial."""
    case = {"cutoff-c": "C", "outage": "B", "outage-receipt": "B", "partial-log": "E"}.get(kind, "A")
    for source in ("internal", "provider", "ingress"):
        path = destination / source / f"{case}.json"
        path.parent.mkdir(parents=True)
        original = fixtures / source / f"{case}.json"
        if source == "provider" and kind in {
            "detail", "late-hidden", "late-visible", "no-occurrence", "tie", "tie-reverse",
            "sequence", "sequence-reverse", "shuffled", "duplicate", "partial-provider",
            "empty", "no-match",
        }:
            data = json.loads(original.read_bytes())
            _history(data, kind)
        elif source == "ingress" and kind in ("partial-log", "outage-receipt"):
            data = json.loads((fixtures / "ingress/E.json").read_bytes())
            data["revision"] = case
            if kind == "partial-log":
                data["intervals"][0][1] = "2026-12-16T09:02:00Z"
        else:
            copyfile(original, path)
            continue
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    return case


class _Emphasis:
    def explain(self, candidate, inputs):
        return candidate.model_copy(update={"emphasis": (inputs.assessment.findings[-1].id,)})


def capture(name: str, tmp_path: Path, fixtures: Path) -> dict:
    """Use the CLI and one real MCP child per attempt, serially on the QA host."""
    if name not in CASES:
        raise ValueError("unknown P05 variation")
    kind = name.removeprefix("time-")
    tmp_path.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=tmp_path) as temp, ExitStack() as stack:
        root = Path(temp)
        sources = root / "sources"
        case = _stage(kind, fixtures, sources)
        if kind in _CUTOFF:
            original = cli.demo_scope

            def scoped(*args, **kwargs):
                # Set the same inclusive boundary on the manifest and coordinator request.
                return original(*args, **kwargs).model_copy(
                    update={"as_of": datetime.fromisoformat(_CUTOFF[kind])}
                )

            stack.enter_context(patch.object(cli, "demo_scope", scoped))
        if kind == "policy":
            stack.enter_context(patch.object(routing, "_ENGINEERING", "Support"))
        row = run_case(case, root / "trial", fixtures=sources,
                       fault=_Emphasis() if kind == "emphasis" else None)
    row["variant"] = name
    row["fingerprints"] = fingerprints(row["result"])
    return row
