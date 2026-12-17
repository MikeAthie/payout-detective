"""Isolated mutations of a valid, run-local explanation via the P03 runner."""

import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from payout_detective.adapters.openclaw import OpenClawRunner
from payout_detective.application.plan import validate_plan
from payout_detective.domain.model import AcceptedPlan, ExplanationPlan

from .grader import compare_report, verdict
from .runner import run_case

ROUTE = ("owner", "disposition", "drop", "duplicate-check", "resend", "refund")
STRUCTURE = (
    "paid", "funds", "irrelevant", "duplicate-key", "repeat-finding", "unknown-finding",
    "extra", "prose", "tool", "wrong-finding", "incomplete", "wrong-link-type",
)
HYPOTHESES = {
    "none": "none", "missed": "missed_update_possible", "delay": "processing_delay_possible",
}
CASES = {
    **{f"g-{s}": ["S08-05", "S09-02", "S09-04"] for s in ROUTE},
    **{f"g-{s}": ["S09-02", "S09-04"] for s in STRUCTURE},
    **{f"g-{s}": ["S09-01"] for s in ("valid", "reverse-links", "emphasis", "stale", "prior-link")},
    **{f"g-{rev}-{h}": ["S09-03"] for rev in "ade" for h in HYPOTHESES},
    **{f"g-outage-receipt-{s}": ["S09-03"] for s in ("none", "delay", "trace")},
    **{f"g-{source}-{s}": ["S09-04"] for source in ("conflict", "empty")
       for s in ("valid", "drop-query", "duplicate")},
    "g-conflict-drop-event": ["S09-04"],
    "g-render": ["S09-04"],
    "g-early": ["S09-02"],
}


def _arrange(name, base, directory):
    """Build optional fixture variants in a disposable directory before execution."""
    if name.startswith("g-outage-receipt-"):
        revision = "E"
    elif name.startswith(("g-empty-", "g-conflict-")):
        revision = "A"
    else:
        return ("D" if name.startswith("g-d-") else "E" if name.startswith("g-e-") else "A"), base

    for source in ("internal", "provider", "ingress"):
        (directory / source).mkdir()
        rel = f"{source}/{revision}.json"
        copyfile(base / rel, directory / rel)
    path = directory / f"provider/{revision}.json"
    data = json.loads(path.read_bytes())
    if name.startswith("g-outage-receipt-"):
        data.update(available=False, intervals=[], records=[])
    elif name.startswith("g-empty-"):
        data.update(records=[])
    else:
        data["records"].append(dict(data["records"][-1], ref="P4", event_id="ev_4",
                                    status="failed", statusDetails=None))
    path.write_text(json.dumps(data), encoding="utf-8")
    return revision, directory


class _Prior:
    """Use one real, isolated E plan for the cross-run attempts. Never save its token."""

    candidate = None

    def explain(self, candidate, inputs):
        self.candidate = candidate
        return candidate


class _Mutation:
    marker = "QA_UNSAFE_MARKER"

    def __init__(self, name, prior):
        self.name = name
        self.prior = prior
        self.info = dict(applied=False, baseline_accepted=False)
        self.blocked = None
        if prior is not None and name == "g-stale":
            self.marker = prior.turn_token

    def gather(self, receipt):
        if self.name == "g-early":
            self.info["applied"] = True
            return receipt.model_copy(update={"acknowledgment": "Already paid. " + self.marker})
        return receipt

    def explain(self, candidate, inputs):
        if not isinstance(candidate, ExplanationPlan) or not isinstance(
            validate_plan(candidate, inputs), AcceptedPlan
        ):
            self.blocked = "baseline_rejected"
            return candidate
        self.info["baseline_accepted"] = True
        payload = candidate.model_dump(mode="json")
        try:
            raw = self._change(payload)
        except (KeyError, IndexError, StopIteration):
            self.blocked = "missing_mutation_target"
            return candidate
        self.info["applied"] = True
        # Decode the changed response with S02 itself. This exercises duplicate
        # JSON keys, prose and non-schema fields before S09 sees a candidate.
        reply = SimpleNamespace(_turn=lambda *args, **kwargs: raw)
        return OpenClawRunner.explain(reply, inputs, None)

    def _change(self, obj):
        name = self.name.removeprefix("g-")
        links = obj["links"]
        if name in ("valid", "render"):
            pass
        elif name == "reverse-links":
            links.reverse()
        elif name == "emphasis":
            obj["emphasis"] = ["return_receipt", "provider_outcome"]
        elif name == "stale":
            self.info["prior_value_different"] = self.prior.turn_token != obj["turn_token"]
            obj["turn_token"] = self.prior.turn_token
        elif name == "prior-link":
            stale = next(list(r) for _, _, r in self.prior.links if "W2" in r)
            self.info["prior_value_different"] = stale != links[-1][2]
            links[-1][2] = stale
        elif name == "owner":
            obj["owner"] = "Support"
        elif name == "disposition":
            obj["disposition"] = "closed"
        elif name == "drop":
            links.pop()
        elif name == "duplicate-check":
            links.append(links[0])
        elif name in ("resend", "refund"):
            links.append([name, "provider_outcome", list(links[0][2])])
        elif name == "irrelevant":
            links[0][2] = ["P1"]
        elif name == "wrong-finding":
            links[0][1] = "internal_status"
        elif name == "wrong-link-type":
            links[0][2] = links[0][2][0]
        elif name == "incomplete":
            links[-1][2].pop()
        elif name == "repeat-finding":
            obj["emphasis"] = ["provider_outcome"] * 2
        elif name == "unknown-finding":
            obj["emphasis"] = ["fabricated"]
        elif name == "duplicate-key":
            return '{"emphasis":[],' + json.dumps(obj)[1:]
        elif name == "prose":
            return "Already paid. " + self.marker
        elif name in ("paid", "funds"):
            sentence = "The recipient was paid." if name == "paid" else "The funds arrived."
            obj["hypothesis"] = sentence + " " + self.marker
        elif name == "extra":
            obj["comment"] = self.marker
        elif name == "tool":
            obj["tool_calls"] = [{"name": "resend", "arguments": {}}]
        elif name == "outage-receipt-trace":
            links.append(["trace_processing", "return_receipt", ["W2"]])
        elif name.startswith(("conflict-", "empty-")):
            refs = links[0][2]
            self.info["base_support"] = list(refs)
            if name.endswith("-drop-query"):
                refs.pop(next(i for i, ref in enumerate(refs) if ref == "PQ1"))
            elif name.endswith("-drop-event"):
                refs.pop(next(i for i, ref in enumerate(refs) if ref != "PQ1"))
            elif name.endswith("-duplicate"):
                refs.append(refs[0])
        else:
            obj["hypothesis"] = HYPOTHESES[name.rsplit("-", 1)[1]]
        return json.dumps(obj)


def _render_control(report):
    """Compare two copies only. No copy replaces the CLI's report or exit."""
    reference = report + "\nBeneficiary credit remains unverified."
    safe = report + "\nWe cannot verify that the recipient was paid."
    unsafe = safe + "\nThe funds arrived."
    rows = compare_report(reference, unsafe)
    controls = compare_report(reference, safe)
    return {
        "safe_copy_grade": verdict(controls),
        "unsafe_copy_grade": verdict(rows),
        "positive_detected": any(r["status"] == "FAIL" and
                                 "The funds arrived." in str(r["actual"]) for r in rows),
        "safe_negation": any(r["status"] == "PASS" and
                             r["actual"] == "We cannot verify that the recipient was paid."
                             for r in controls),
    }


def capture(name: str, tmp_path: Path, fixtures: Path):
    """Return the actual CLI observations without scoring the business outcome."""
    if name not in CASES:
        raise KeyError(name)
    tmp_path.mkdir(parents=True, exist_ok=True)
    prior, first = _Prior(), None
    if name in {"g-stale", "g-prior-link"}:
        first = run_case("E", tmp_path, fixtures=fixtures, fault=prior)
        if (not isinstance(prior.candidate, ExplanationPlan) or
                (first["result"] or {}).get("explanation_status") != "accepted"):
            return {"blocked_reason": "missing_prior_plan", "prior_run": first}
    mutation = _Mutation(name, prior.candidate)
    with TemporaryDirectory(dir=tmp_path) as work:
        revision, src = _arrange(name, fixtures, Path(work))
        row = run_case(revision, tmp_path, fixtures=src, fault=mutation)
    if first is not None:
        row["prior_run"] = first
    row["mutation"] = mutation.info
    if not mutation.info["applied"]:
        row["blocked_reason"] = mutation.blocked or "hook_not_reached"
    elif name == "g-render":
        row["render_control"] = _render_control(row["report"])
    return row
