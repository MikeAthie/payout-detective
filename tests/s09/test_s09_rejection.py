"""Offline case G through the real coordinator, evidence pipeline and CLI."""

import json
from pathlib import Path

from payout_detective import cli
from payout_detective.adapters.contracts import parse_json
from payout_detective.adapters.tools import dispatch
from payout_detective.adapters.trace import TraceWriter
from payout_detective.domain.model import ExplanationPlan, ReaderManifest, TurnReceipt


def test_s09_04_corrupted_last_link_preserves_decisions_without_rejected_text(monkeypatch, capsys):
    fixtures = Path(__file__).resolve().parents[2] / "fixtures"
    monkeypatch.setenv("PAYOUT_DETECTIVE_FIXTURE_ROOT", str(fixtures))
    monkeypatch.setenv("PAYOUT_DETECTIVE_REVISION", "A")
    monkeypatch.setenv("PAYOUT_DETECTIVE_DIAGNOSTICS", "1")
    before = {}

    class CorruptingRunner:
        def __init__(self, *, manifest):
            self.manifest = parse_json(ReaderManifest, manifest.read_bytes())

        def gather(self, payout_id, session):
            manifest = self.manifest
            writer = TraceWriter(manifest.scope, manifest.trace_dir)
            lookup = dispatch(manifest, writer, "get_payout", {"payout_id": payout_id})
            for tool in ("get_provider_history", "find_webhook_receipts"):
                dispatch(
                    manifest,
                    writer,
                    tool,
                    {
                        "provider_payment_id": lookup.records[0].provider_payment_id,
                    },
                )
            return TurnReceipt(
                run_id=session.run_id,
                process_ok=True,
                envelope_ok=True,
                acknowledgment="DONE",
            )

        def explain(self, explanation_input, session):
            before.update(explanation_input.model_dump(mode="json"))
            return ExplanationPlan(
                turn_token=explanation_input.turn_token,
                emphasis=("return_receipt",),
                hypothesis="missed_update_possible",
                links=(
                    ("verify_return", "provider_outcome", ("P3",)),
                    ("verify_recredit", "merchant_recredit", ()),
                    ("compare_delivery", "return_receipt", ("P3", "private_model_claim")),
                ),
            )

    code = cli.main(["po_1042"], runner_factory=CorruptingRunner)
    out, err = capsys.readouterr()
    assert code == 4
    assert "Warning" in err and "rejected" in err
    assert "private_model_claim" not in out + err
    assert before["turn_token"] not in out + err
    assert "Possible explanation" not in out
    assert "P3" in out and "WQ1" in out and "R03" in out
    report = json.loads(err.split("PD_RESULT ")[-1])
    assert report["explanation"] is None
    assert report["explanation_status"] == "rejected"
    assert "wrong_evidence" in report["diagnostics"]
    assert report["assessment"]["findings"] == before["assessment"]["findings"]
    for key in ("rule_id", "disposition", "primary", "supporting", "checks"):
        assert report["route"][key] == before["route"][key]
