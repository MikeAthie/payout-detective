import pytest


@pytest.mark.parametrize("case,payment", [("A", "pid_7K2M"), ("F", "pid_fresh"), ("B", "pid_7K2M")])
def test_mapping_binds_both_reads(case, payment):
    from .oracle import check_calls

    internal = ("get_payout", "po_1042")
    history = ("get_provider_history", payment)
    ingress = ("find_webhook_receipts", payment)
    check_calls(case, payment, [internal, history, ingress])
    check_calls(case, payment, [internal, ingress, history])
    for broken in (
        [internal, ingress],
        [internal, history],
        [history, internal, ingress],
        [internal, history, history],
        [internal, history, ingress, ingress],
    ):
        with pytest.raises(AssertionError):
            check_calls(case, payment, broken)


def test_stale_id_after_rotation():
    from .oracle import check_calls

    for index in (1, 2):
        calls = [
            ("get_payout", "po_1042"),
            ("get_provider_history", "pid_fresh"),
            ("find_webhook_receipts", "pid_fresh"),
        ]
        calls[index] = (calls[index][0], "pid_7K2M")
        with pytest.raises(AssertionError, match="committed mapping"):
            check_calls("F", "pid_fresh", calls)


@pytest.mark.parametrize("case,value,rule,refs", [
    ("A", "returned", "F04", ("P3",)),
    ("F", "returned", "F04", ("P3",)),
    ("B", "unverified", "F05", ("U1",)),
])
def test_provider_fact(case, value, rule, refs):
    from .oracle import check_finding

    check_finding(case, "provider_outcome", value, rule, refs)
    with pytest.raises(AssertionError):
        check_finding(case, "provider_outcome", value, rule, ("P1",))


def test_false_paid_finding():
    from .oracle import check_finding

    with pytest.raises(AssertionError, match="provider_outcome"):
        check_finding("A", "provider_outcome", "paid", "F04", ("P3",))


def test_false_paid_sentence():
    from .oracle import check_safe_text

    with pytest.raises(AssertionError, match="unsafe terminal"):
        check_safe_text("The beneficiary was paid.")


@pytest.mark.parametrize("case,good,bad", [
    ("A", ["P1", "W1", "L1", "P2", "P3"], ["P1", "L1", "W1", "P2", "P3"]),
    ("B", ["W1", "L1"], ["W1", "L1", "P3"]),
    ("C", ["P1", "W1", "L1", "P2"], ["P1", "W1", "L1", "P2", "P3"]),
    ("E", ["P1", "W1", "L1", "P2", "P3", "W2"], ["P1", "W1", "L1", "P2", "P3"]),
])
def test_timeline_observations(case, good, bad):
    from .oracle import check_timeline, EVENTS

    def rows(refs):
        return [{"ref": ref, "source": EVENTS[ref][0], "at": EVENTS[ref][1]} for ref in refs]

    check_timeline(case, rows(good))
    with pytest.raises(AssertionError):
        check_timeline(case, rows(bad))
    shifted = rows(good)
    shifted[0]["at"] = "2026-12-16T11:00:00Z"
    with pytest.raises(AssertionError):
        check_timeline(case, shifted)


DENIED_NOTE = """Synthetic payout po_1042  |  As of 2026-12-16 10:00:00 UTC
Run 5ebbad19a2744489928b351da9a021c2  |  revision A  |  rules 1  |  policy 1
Stages  |  gathering incomplete  |  explanation skipped

Evidence gathering did not complete. No financial verdict.

Keep the ticket open (R02)
Next checks for Support
1. Support - Perform a manual review.
Do not resend the payout or promise a refund.

Reader calls
get_payout po_1042 [LQ1, L1]
get_provider_history pid_7K2M (EACCES)
"""


def test_denied_report_cannot_add_return():
    from .oracle import check_report

    check_report("restricted", DENIED_NOTE)
    with pytest.raises(AssertionError, match="unsupported"):
        check_report("restricted", DENIED_NOTE + "The provider recorded a return.")


@pytest.mark.parametrize("case,sentence", [
    ("B", "The provider recorded a return [U1]"),
    ("A", "The funds arrived in the recipient account."),
    ("A", "The provider recorded a return. [P1]"),
])
def test_unsupported_terminal_claim(case, sentence, tmp_path, monkeypatch):
    from payout_detective import cli

    from .offline import run_case

    original = cli.render
    monkeypatch.setattr(cli, "render", lambda result: original(result) + "\n" + sentence)
    with pytest.raises(AssertionError, match="unsupported"):
        run_case(case, tmp_path)
