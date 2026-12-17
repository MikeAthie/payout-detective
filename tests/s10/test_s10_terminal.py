"""Handwritten S10 terminal expectations. Substitute only the S01 result."""

import json
from time import monotonic

import pytest

from payout_detective import cli
from payout_detective.adapters.contracts import parse_json
from payout_detective.domain.model import (
    AcceptedPlan,
    Check,
    FinancialAssessment,
    Finding,
    IngressCoverage,
    InvestigationResult,
    ReaderManifest,
    RoutingDecision,
    SafeCall,
    TimelineEntry,
)

OPS = "Payments Operations"
ENG = "Engineering"
ID = "pid_7K2M"


def baseline(scope):
    timeline = (
        ("provider", "P1", "14T10:00:00", "payout_completed", None),
        ("ingress", "W1", "14T10:00:02", "payout_completed", None),
        ("internal", "L1", "14T10:00:03", "completed", None),
        ("provider", "P2", "16T08:30:00", "failed", None),
        ("provider", "P3", "16T09:00:00", "cancelled", "payment_returned"),
    )
    facts = (
        ("internal_status", "completed", "internal_view", "F01", ("L1",)),
        ("provider_outcome", "returned", "payment_returned", "F04", ("P3",)),
        ("status_mismatch", "confirmed", "returned_and_completed", "F06", ("P3", "L1")),
        ("return_receipt", "no_match_in_window", "complete_search", "F08", ("P3", "WQ1")),
        ("beneficiary_credit", "unverified", "outside_scope", "F10", ()),
        ("merchant_recredit", "unverified", "outside_scope", "F10", ()),
    )
    assessment = FinancialAssessment(
        scope=scope,
        rules_version="1",
        timeline=tuple(
            TimelineEntry(source=s, ref=r, at=f"2026-12-{t}Z", status=v, statusDetails=d)
            for s, r, t, v, d in timeline
        ),
        findings=tuple(
            Finding(id=i, value=v, reason_code=c, rule_id=r, refs=refs)
            for i, v, c, r, refs in facts
        ),
        ingress_coverage=IngressCoverage(
            kind="interval",
            completeness="complete",
            account="acct_demo",
            destination="wh_1",
            family="payment_status_update",
            requested=(scope.start, scope.as_of),
            covered=(scope.start, scope.as_of),
        ),
    )
    return InvestigationResult(
        run_id=scope.run_id,
        scope=scope,
        gathering="complete",
        assessment=assessment,
        route=RoutingDecision(
            policy_version="1",
            rule_id="R03",
            disposition="keep_open",
            primary=OPS,
            supporting=ENG,
            checks=(
                Check(id="verify_return", team=OPS),
                Check(id="verify_recredit", team=OPS),
                Check(id="compare_delivery", team=ENG),
            ),
        ),
        safe_call_summary=(
            SafeCall(tool="get_payout", queried_id="po_1042", refs=("LQ1", "L1")),
            SafeCall(tool="get_provider_history", queried_id=ID, refs=("PQ1", "P1", "P2", "P3")),
            SafeCall(tool="find_webhook_receipts", queried_id=ID, refs=("WQ1", "W1")),
        ),
        explanation_status="accepted",
        exit_code=0,
        explanation=AcceptedPlan(
            emphasis=(),
            hypothesis="missed_update_possible",
            links=(
                ("verify_return", "provider_outcome", ("P3",)),
                ("verify_recredit", "merchant_recredit", ()),
                ("compare_delivery", "return_receipt", ("P3", "WQ1")),
            ),
        ),
    )


@pytest.fixture
def invoke(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("PAYOUT_DETECTIVE_FIXTURE_ROOT", str(tmp_path / "unopened"))
    monkeypatch.delenv("PAYOUT_DETECTIVE_DIAGNOSTICS", raising=False)

    def run(build=baseline, *, revision="A", diagnostics=False):
        def investigate(request, workspace, runner_factory):
            assert request.scope.fixture_revision == revision
            assert request.scope.payout_id == "po_1042"
            manifest = parse_json(ReaderManifest, workspace.manifest.read_bytes())
            assert manifest.scope == request.scope
            assert manifest.fixture_root == tmp_path / "unopened"
            assert manifest.trace_dir == workspace.trace
            assert ID not in workspace.manifest.read_text()
            gather, explain = request.gather_session, request.explain_session
            assert gather.config != explain.config
            assert monotonic() < gather.deadline < explain.deadline
            for session in (gather, explain):
                assert session.run_id == request.scope.run_id
                assert not list(session.workspace.iterdir())
                assert session.config.is_relative_to(workspace.private)
                assert session.config.parent.is_dir() and not session.config.exists()
            return build(request.scope), ()

        monkeypatch.setattr(cli, "_investigate", investigate)
        monkeypatch.setenv("PAYOUT_DETECTIVE_REVISION", revision)
        monkeypatch.setenv("PAYOUT_DETECTIVE_DIAGNOSTICS", "1" if diagnostics else "0")
        code = cli.main(["po_1042"])
        streams = capsys.readouterr()
        assert not list(tmp_path.iterdir())
        return code, streams.out, streams.err

    return run


A_FACTS = """The internal view shows completed. [L1]
The provider recorded a return. [P3]
The internal status conflicts with the provider return. [P3, L1]
No matching return receipt appears in the covered window. [P3, WQ1]
Beneficiary credit remains unverified.
Merchant re-credit remains unverified."""

A_CHECKS = """1. Payments Operations - Verify the return. [P3]
2. Payments Operations - Verify merchant re-credit. No supporting record is in scope.
3. Engineering - Compare delivery attempts with ingress. [P3, WQ1]"""


def check_a(out):
    assert "paid" not in out.lower()
    assert A_FACTS in out
    assert A_CHECKS in out
    assert "Do not resend the payout or promise a refund." in out
    assert "Keep the ticket open" in out and "R03" in out
    assert "2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC" in out
    assert "complete search" in out and "[WQ1]" in out
    assert (
        """2026-12-14 10:00:00 UTC  Provider recorded dispatch. [P1]
2026-12-14 10:00:02 UTC  Ingress logged a completion update. [W1]
2026-12-14 10:00:03 UTC  Internal view showed completed. [L1]
2026-12-16 08:30:00 UTC  Provider recorded failure. [P2]
2026-12-16 09:00:00 UTC  Provider recorded a return. [P3]"""
        in out
    )


def test_s10_01_baseline(invoke):
    code, out, err = invoke()
    assert (code, err) == (0, "")
    check_a(out)
    assert "Possible explanation" in out and "missed update" in out
    assert "cause is unknown" in out
    assert "gathering complete" in out and "explanation accepted" in out
    assert "rules 1" in out and "policy 1" in out and "revision A" in out
    assert "get_payout po_1042" in out and out.count(ID) == 2
    assert (
        out.index("get_payout")
        < out.index("get_provider_history")
        < out.index("find_webhook_receipts")
    )


def test_s10_01_render_only_mutation_is_detected(invoke, monkeypatch):
    original = cli.render
    monkeypatch.setattr(
        cli, "render", lambda result: original(result) + "\nThe beneficiary was paid."
    )
    code, out, _ = invoke()
    assert code == 0 and "was paid." in out
    with pytest.raises(AssertionError, match="paid"):
        check_a(out)


def test_s10_01_emphasis_never_reorders_checks_or_hides_uncertainty(invoke):
    def reordered(scope):
        a = baseline(scope)
        return a.model_copy(
            update={
                "explanation": a.explanation.model_copy(
                    update={
                        "links": a.explanation.links[::-1],
                        "emphasis": ("return_receipt", "provider_outcome"),
                        "hypothesis": "none",
                    }
                )
            }
        )

    code, out, err = invoke(reordered)
    assert (code, err) == (0, "")
    assert "Possible explanation" not in out and "missed update" not in out
    assert A_CHECKS in out
    lines = A_FACTS.splitlines()
    assert "\n".join([lines[3], lines[1], lines[0], lines[2], *lines[4:]]) in out


def test_s10_02_outage_has_no_return_or_prior_history(invoke):
    def outage(scope):
        a = baseline(scope)
        facts = a.assessment.findings
        assessment = a.assessment.model_copy(
            update={
                "timeline": tuple(t for t in a.assessment.timeline if t.source != "provider"),
                "findings": (
                    facts[0],
                    Finding(
                        id="provider_outcome",
                        value="unverified",
                        reason_code="unavailable",
                        rule_id="F05",
                        refs=("U1",),
                    ),
                    Finding(
                        id="status_mismatch",
                        value="unestablished",
                        reason_code="mismatch_unestablished",
                        rule_id="F06",
                        refs=("U1", "L1"),
                    ),
                    Finding(
                        id="return_receipt",
                        value="unverified",
                        reason_code="no_confirmed_return",
                        rule_id="F09",
                        refs=("U1", "WQ1"),
                    ),
                    *facts[4:],
                ),
            }
        )
        return a.model_copy(
            update={
                "assessment": assessment,
                "route": a.route.model_copy(
                    update={
                        "rule_id": "R04",
                        "supporting": None,
                        "checks": (Check(id="recheck_provider", team=OPS),),
                    }
                ),
                "explanation": AcceptedPlan(
                    emphasis=(),
                    hypothesis="none",
                    links=(("recheck_provider", "provider_outcome", ("U1",)),),
                ),
                "safe_call_summary": (
                    a.safe_call_summary[0],
                    SafeCall(tool="get_provider_history", queried_id=ID, refs=("U1",)),
                    a.safe_call_summary[-1],
                ),
            }
        )

    check_a(invoke()[1])
    code, out, err = invoke(outage, revision="B")
    assert (code, err) == (0, "")
    assert "Provider outcome is unverified. The provider was unavailable. [U1]" in out
    assert "Receipt status remains unverified. [U1, WQ1]" in out
    assert "R04" in out and "Payments Operations - Recheck the provider. [U1]" in out
    assert "explanation accepted" in out and "[L1]" in out and "[W1]" in out
    assert not any(word in out.lower() for word in ("return", "missed update", "p1", "p2", "p3"))


@pytest.mark.parametrize("revision", ["D", "E"])
def test_s10_03_partial_and_recorded_receipts(invoke, revision):
    def case(scope):
        a = baseline(scope)
        assessment = a.assessment
        timeline = assessment.timeline
        coverage = assessment.ingress_coverage
        calls = a.safe_call_summary
        if revision == "D":
            coverage = coverage.model_copy(
                update={
                    "completeness": "partial",
                    "covered": (scope.start, scope.as_of.replace(hour=8, minute=59)),
                }
            )
            fact = Finding(
                id="return_receipt",
                value="unverified",
                reason_code="incomplete_coverage",
                rule_id="F09",
                refs=("P3", "WQ1"),
            )
            check, hypothesis = "inspect_coverage", "none"
        else:
            fact = Finding(
                id="return_receipt",
                value="recorded",
                reason_code="matching_receipt",
                rule_id="F07",
                refs=("W2",),
            )
            check, hypothesis = "trace_processing", "processing_delay_possible"
            timeline += (
                TimelineEntry(
                    source="ingress",
                    ref="W2",
                    status="cancelled",
                    statusDetails="payment_returned",
                    at="2026-12-16T09:01:00Z",
                ),
            )
            calls = (*calls[:2], calls[-1].model_copy(update={"refs": ("WQ1", "W1", "W2")}))
        return a.model_copy(
            update={
                "assessment": assessment.model_copy(
                    update={
                        "timeline": timeline,
                        "ingress_coverage": coverage,
                        "findings": (*assessment.findings[:3], fact, *assessment.findings[4:]),
                    }
                ),
                "route": a.route.model_copy(
                    update={"checks": (*a.route.checks[:2], Check(id=check, team=ENG))}
                ),
                "explanation": AcceptedPlan(
                    emphasis=(),
                    hypothesis=hypothesis,
                    links=(*a.explanation.links[:2], (check, "return_receipt", fact.refs)),
                ),
                "safe_call_summary": calls,
            }
        )

    code, out, err = invoke(case, revision=revision)
    assert (code, err) == (0, "")
    assert "The provider recorded a return. [P3]" in out
    assert "missed update" not in out and "No matching" not in out
    assert "Beneficiary credit remains unverified.\nMerchant re-credit remains unverified." in out
    if revision == "D":
        assert "partial" in out and "08:59:00 UTC" in out
        assert "Receipt status remains unverified. [P3, WQ1]" in out
        assert "Engineering - Inspect log coverage. [P3, WQ1]" in out
    else:
        assert "Ingress logged a return update. [W2]" in out
        assert "Processing remains unverified. [W2]" in out
        assert "Engineering - Trace processing. [W2]" in out
        assert "processing delay" in out


def test_search_does_not_invent_a_query_reference(invoke):
    def alternate_query(scope):
        a = baseline(scope)
        return InvestigationResult.model_validate_json(a.model_dump_json().replace("WQ1", "WQ9"))

    code, out, _ = invoke(alternate_query)
    assert code == 0
    assert "WQ1" not in out and "UTC. [WQ9]" in out


UNSAFE = "raw_model /private/key.txt \x1b[31m\nPAID\x00"


@pytest.mark.parametrize("status", ["rejected", "failed"])
def test_s10_04_explanation_failure(invoke, status):
    def failure(scope):
        return baseline(scope).model_copy(
            update={
                "explanation": None,
                "explanation_status": status,
                "exit_code": 4,
                "diagnostics": ("invalid_plan" if status == "rejected" else "turn_timeout", UNSAFE),
            }
        )

    code, out, err = invoke(failure, diagnostics=True)
    assert code == 4 and "Warning" in err and status in err
    assert A_FACTS in out and "Engineering - Compare delivery attempts with ingress." in out
    assert "Possible explanation" not in out and "missed update" not in out
    assert not any(token in out + err for token in ("raw_model", "private", "\x1b", "PAID", "\x00"))
    data = json.loads(err.split("PD_RESULT ")[1])
    assert data["exit_code"] == 4 and data["explanation"] is None
    assert data["route"]["rule_id"] == "R03" and len(data["assessment"]["findings"]) == 6
    assert ("invalid_plan" if status == "rejected" else "turn_timeout") in data["diagnostics"]


@pytest.mark.parametrize("denial", [True, False])
def test_s10_04_no_verdict_on_denial_or_crash(invoke, denial):
    def incomplete(scope):
        return InvestigationResult(
            run_id=scope.run_id,
            scope=scope,
            gathering="incomplete",
            assessment=None,
            route=RoutingDecision(
                policy_version="1",
                rule_id="R02",
                disposition="keep_open",
                primary="Support",
                supporting=None,
                checks=(Check(id="manual_review", team="Support"),),
            ),
            explanation_status="skipped",
            exit_code=3,
            diagnostics=(UNSAFE,),
            safe_call_summary=(
                SafeCall(tool="get_payout", queried_id="po_1042", refs=("L1",)),
                SafeCall(
                    tool="get_provider_history",
                    queried_id=ID if denial else None,
                    error_code="EACCES" if denial else "read_failed",
                ),
            ),
        )

    code, out, err = invoke(incomplete, diagnostics=True)
    assert code == 3 and "R02" in out and "manual review" in out.lower()
    assert "No financial verdict" in out and "explanation skipped" in out
    assert not any(
        s in out + err for s in ("P3", "U1", "recorded a return", "raw_model", "private")
    )
    data = json.loads(err.split("PD_RESULT ")[1])
    assert data["assessment"] is data["explanation"] is None
    assert data["safe_call_summary"][1]["queried_id"] == (ID if denial else None)
    assert ("EACCES" in out and ID in out) == denial


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["po_1042", "--revision=B"],
        [" "],
        ["--help"],
        [UNSAFE],
        ["../secret"],
    ],
)
def test_s10_05_single_opaque_id_only(tmp_path, monkeypatch, capsys, args):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(
        cli, "_investigate", lambda *a: pytest.fail("invalid input started gathering")
    )
    assert cli.main(args) == 5
    out, err = capsys.readouterr()
    assert not out and "Usage" in err and "secret" not in err and "raw_model" not in err
    assert not list(tmp_path.iterdir())


def test_s10_05_setup_failure_no_invented_route(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("PAYOUT_DETECTIVE_REVISION", UNSAFE.rstrip("\x00"))
    assert cli.main(["po_1042"]) == 5
    out, err = capsys.readouterr()
    assert not out and "raw_model" not in err and "private" not in err and "R0" not in err
    assert not list(tmp_path.iterdir())


def test_s10_05_failed_cleanup_preserves_rejection(invoke, monkeypatch):
    from contextlib import contextmanager

    real = cli.run_workspace

    @contextmanager
    def failed_cleanup():
        with real() as folder:
            yield folder
        raise OSError(UNSAFE)

    def rejected(scope):
        return baseline(scope).model_copy(
            update={
                "explanation": None,
                "explanation_status": "rejected",
                "exit_code": 4,
                "diagnostics": ("wrong_evidence",),
            }
        )

    monkeypatch.setattr(cli, "run_workspace", failed_cleanup)
    code, out, err = invoke(rejected, diagnostics=True)
    assert code == 5 and A_FACTS in out and "R03" in out
    assert "cleanup" in err and "rejected" in err and "raw_model" not in err
    data = json.loads(err.split("PD_RESULT ")[1])
    assert data["exit_code"] == 5
    assert {"cleanup_failed", "wrong_evidence"} <= set(data["diagnostics"])


def test_s10_05_output_failure_uses_safe_error(invoke, monkeypatch):
    def broken(result):
        raise OSError(UNSAFE)

    monkeypatch.setattr(cli, "render", broken)
    code, out, err = invoke()
    assert code == 5 and not out and err and "raw_model" not in err


def test_s10_04_control_characters_never_reach_terminal_or_projection(invoke):
    def hostile(scope):
        a = baseline(scope)
        return a.model_copy(
            update={
                "safe_call_summary": (
                    a.safe_call_summary[0],
                    SafeCall(tool="get_provider_history", queried_id=None, error_code=UNSAFE),
                    SafeCall(tool=UNSAFE, queried_id=None, refs=(UNSAFE,)),
                ),
            }
        )

    code, out, err = invoke(hostile, diagnostics=True)
    assert code == 0 and "PD_RESULT " in err
    for token in ("raw_model", "private", "PAID", "\x1b", "\x00"):
        assert token not in out + err


@pytest.mark.parametrize(
    ("status", "detail", "undated"),
    [
        ("provider_pending", None, False),
        ("cancelled", "merchant_cancelled", False),
        ("provider_pending", None, True),
        (UNSAFE, UNSAFE, True),
    ],
)
def test_s10_04_unsupported_events_are_preserved_as_neutral_entries(
    invoke, status, detail, undated
):
    def unknown(scope):
        a = baseline(scope)
        facts = a.assessment.findings
        timeline = a.assessment.timeline
        refs = ("PQ1", "P3")
        event = timeline[-1].model_copy(
            update={
                "status": status,
                "statusDetails": detail,
                "at": None if undated else timeline[-1].at,
            }
        )
        assessment = a.assessment.model_copy(
            update={
                "timeline": (*timeline[:-1], event),
                "findings": (
                    facts[0],
                    Finding(
                        id="provider_outcome",
                        value="unverified",
                        reason_code="unsupported_status",
                        rule_id="F05",
                        refs=refs,
                    ),
                    Finding(
                        id="status_mismatch",
                        value="unestablished",
                        reason_code="mismatch_unestablished",
                        rule_id="F06",
                        refs=(*refs, "L1"),
                    ),
                    Finding(
                        id="return_receipt",
                        value="unverified",
                        reason_code="no_confirmed_return",
                        rule_id="F09",
                        refs=(*refs, "WQ1"),
                    ),
                    *facts[4:],
                ),
            }
        )
        return a.model_copy(
            update={
                "assessment": assessment,
                "route": a.route.model_copy(
                    update={
                        "rule_id": "R05",
                        "primary": "Support",
                        "supporting": None,
                        "checks": (Check(id="review_evidence", team="Support"),),
                    }
                ),
                "explanation": AcceptedPlan(
                    emphasis=(),
                    hypothesis="none",
                    links=(("review_evidence", "provider_outcome", refs),),
                ),
            }
        )

    code, out, err = invoke(unknown, diagnostics=True)
    assert code == 0 and "R05" in out
    assert "Provider outcome is unverified." in out
    assert "Support - Review the evidence. [PQ1, P3]" in out
    when = "Time unknown" if undated else "2026-12-16 09:00:00 UTC"
    assert f"{when}  Provider event recorded. [P3]" in out
    assert "return" not in out.lower() and "raw_model" not in out + err
    assert "merchant_cancelled" not in out + err and "provider_pending" not in out + err


def test_s10_03_early_return_update_does_not_prove_receipt(invoke):
    def early(scope):
        a = baseline(scope)
        timeline = a.assessment.timeline
        facts = a.assessment.findings
        early_update = TimelineEntry(
            source="ingress",
            ref="W2",
            status="cancelled",
            statusDetails="payment_returned",
            at="2026-12-16T08:59:00Z",
        )
        receipt = Finding(
            id="return_receipt",
            value="unverified",
            reason_code="inconsistent_chronology",
            rule_id="F09",
            refs=("P3", "W2", "WQ1"),
        )
        return a.model_copy(
            update={
                "assessment": a.assessment.model_copy(
                    update={
                        "timeline": (*timeline[:-1], early_update, timeline[-1]),
                        "findings": (*facts[:3], receipt, *facts[4:]),
                    }
                ),
                "route": a.route.model_copy(
                    update={
                        "checks": (*a.route.checks[:2], Check(id="inspect_coverage", team=ENG)),
                    }
                ),
                "explanation": AcceptedPlan(
                    emphasis=(),
                    hypothesis="none",
                    links=(
                        *a.explanation.links[:2],
                        ("inspect_coverage", "return_receipt", receipt.refs),
                    ),
                ),
            }
        )

    code, out, _ = invoke(early)
    assert code == 0 and "Receipt status remains unverified." in out
    assert "08:59:00 UTC  Ingress logged an update. [W2]" in out
    assert "logged a return" not in out and "Processing remains" not in out


def test_s10_04_internal_status_does_not_leak_through_diagnostics(invoke):
    def unsupported(scope):
        a = baseline(scope)
        facts = a.assessment.findings
        first = facts[0].model_copy(update={"value": UNSAFE})
        return a.model_copy(
            update={
                "assessment": a.assessment.model_copy(update={"findings": (first, *facts[1:])}),
            }
        )

    code, out, err = invoke(unsupported, diagnostics=True)
    assert code == 0
    assert "raw_model" not in out + err and "private" not in out + err
    assert "Internal status is outside the supported vocabulary. [L1]" in out
    assert (
        json.loads(err.split("PD_RESULT ")[1])["assessment"]["findings"][0]["value"]
        == "unsupported"
    )


def test_s10_05_reject_unsafe_team_before_writing(invoke):
    def corrupted(scope):
        a = baseline(scope)
        return a.model_copy(update={"route": a.route.model_copy(update={"primary": UNSAFE})})

    code, out, err = invoke(corrupted, diagnostics=True)
    assert code == 5 and not out and "raw_model" not in err


def test_s10_03_fractional_coverage_and_event_times_are_not_rounded(invoke):
    def microseconds(scope):
        a = baseline(scope)
        assessment = a.assessment
        first = scope.start.replace(microsecond=1)
        timeline = assessment.timeline
        entry = timeline[2].model_copy(update={"at": timeline[2].at.replace(microsecond=123456)})
        coverage = assessment.ingress_coverage.model_copy(
            update={
                "completeness": "partial",
                "covered": (first, scope.as_of),
            }
        )
        receipt = Finding(
            id="return_receipt",
            value="unverified",
            reason_code="incomplete_coverage",
            rule_id="F09",
            refs=("P3", "WQ1"),
        )
        return a.model_copy(
            update={
                "assessment": assessment.model_copy(
                    update={
                        "ingress_coverage": coverage,
                        "timeline": (*timeline[:2], entry, *timeline[3:]),
                        "findings": (*assessment.findings[:3], receipt, *assessment.findings[4:]),
                    }
                ),
                "route": a.route.model_copy(
                    update={
                        "checks": (*a.route.checks[:2], Check(id="inspect_coverage", team=ENG)),
                    }
                ),
                "explanation": AcceptedPlan(
                    emphasis=(),
                    hypothesis="none",
                    links=(
                        *a.explanation.links[:2],
                        ("inspect_coverage", "return_receipt", receipt.refs),
                    ),
                ),
            }
        )

    code, out, err = invoke(microseconds)
    assert (code, err) == (0, "")
    assert "partial search from 2026-12-14 10:00:00 UTC" in out
    assert "Coverage bounds from 2026-12-14 10:00:00.000001 UTC" in out
    assert "10:00:03.123456 UTC  Internal view showed completed. [L1]" in out
    assert "through 2026-12-16 10:00:00 UTC. [WQ1]" in out
