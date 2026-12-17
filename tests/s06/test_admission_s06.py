"""S06-01 through S06-04. The expected findings never come from the readers."""

from datetime import timedelta

import pytest
from pydantic import ValidationError

from payout_detective.application.admission import admit
from payout_detective.domain.model import UnknownCoverage


def change(obj, **values):
    # Exercise the trust boundary even with injected, unvalidated frozen copies.
    return obj.model_copy(update=values)


def replace_call(calls, index, **values):
    return calls[:index] + (change(calls[index], **values),) + calls[index + 1 :]


def replace_result(calls, index, **values):
    return replace_call(calls, index, result=change(calls[index].result, **values))


def blocked(scope, calls, done, expected="invalid"):
    outcome = admit(scope, calls, done)
    assert outcome.gathering == expected
    assert outcome.evidence is None
    assert outcome.diagnostics
    return outcome


@pytest.mark.parametrize("reverse", [False, True])
def test_01_admit_both_orders_as_immutable_evidence(scope, calls, done, reverse):
    if reverse:
        first, second, third = calls
        calls = (
            first,
            change(second, tool=third.tool, result=third.result),
            change(third, tool=second.tool, result=second.result),
        )
    result = admit(scope, calls, done)
    assert result.gathering == "complete"
    assert result.diagnostics == ()
    assert [s.tool for s in result.safe_call_summary] == [c.tool for c in calls]
    assert [s.queried_id for s in result.safe_call_summary] == [
        "po_1042",
        "pid_rotated",
        "pid_rotated",
    ]
    evidence = result.evidence
    assert evidence.scope == scope
    assert evidence.attempt.provider_payment_id == "pid_rotated"
    assert evidence.attempt.attempt_id == "a_1"
    assert evidence.provider.records[0].ref == "P3"
    assert evidence.ingress.query_ref == "WQ1"
    with pytest.raises(ValidationError):
        evidence.internal.records[0].status = "paid"
    assert isinstance(evidence.provider.records, tuple)


@pytest.mark.parametrize(
    "values",
    [
        {"sequence": 4},
        {"call_id": "c_1"},
        {"run_id": "other"},
        {"scope_id": "wrong"},
        {"fixture_revision": "B"},
        {"status": "pending"},
        {"status": "error"},
        {"error_code": "EACCES"},
        {"result": None},
        {"retrieved_at": None},
        {"tool": "get_payout"},
        {"tool": "other"},
        {"arguments_json": '{"provider_payment_id":"secret"}'},
        {"arguments_json": '{"provider_payment_id":"pid_rotated","cutoff":"secret"}'},
        {"arguments_json": '{"provider_payment_id":42}'},
        {
            "arguments_json": '{"provider_payment_id":"secret","provider_payment_id":"pid_rotated"}'
        },
        {"arguments_json": '{"provider_payment_id":'},
    ],
)
def test_01_reject_bad_trace_without_echo(scope, calls, done, values):
    result = blocked(scope, replace_call(calls, 1, **values), done)
    assert "secret" not in result.model_dump_json()


def test_01_reject_guess_repetition_and_overlap(scope, calls, done):
    internal, provider, ingress = calls
    blocked(scope, (change(provider, sequence=1),), done)
    blocked(
        scope,
        (
            internal,
            provider,
            change(ingress, tool=provider.tool, result=provider.result),
        ),
        done,
    )
    blocked(scope, calls + (change(ingress, call_id="c_4", sequence=4),), done)
    blocked(scope, replace_call(calls, 1, started_at=internal.started_at), done)
    blocked(scope, replace_call(calls, 1, retrieved_at=internal.started_at), done)
    blocked(scope, calls, change(done, run_id="other"))
    blocked(
        scope,
        replace_result(
            calls, 0, records=(change(internal.result.records[0], attempt_id="other"),)
        ),
        done,
    )


@pytest.mark.parametrize(
    "index, field, value",
    [
        (1, "queried_id", "pid_other"),
        (2, "source", "provider"),
        (1, "schema_version", "2"),
        (1, "reason_code", "unexpected"),
        (2, "outcome", "ambiguous"),
    ],
)
def test_01_reject_result_mismatch(scope, calls, done, index, field, value):
    blocked(scope, replace_result(calls, index, **{field: value}), done)


@pytest.mark.parametrize("outcome", ["not_found", "ambiguous"])
def test_02_identity_stop_needs_sole_lookup_and_done(scope, calls, done, outcome):
    stop = replace_result(calls, 0, outcome=outcome, reason_code=outcome, records=())
    blocked(scope, stop[:1], done, "identity_unresolved")
    blocked(scope, stop[:2], done)
    blocked(scope, stop[:1], change(done, acknowledgment="paid"))
    blocked(scope, stop[:1], change(done, process_ok=False), "incomplete")


@pytest.mark.parametrize("ack", ["done", "DONE\n", "paid", "", None])
def test_02_reject_narrative_even_if_all_calls_complete(scope, calls, done, ack):
    result = blocked(scope, calls, change(done, acknowledgment=ack))
    assert ack != "paid" or "paid" not in result.model_dump_json()


def test_03_outage_requires_the_other_reader(scope, calls, done):
    outage = replace_result(
        calls,
        1,
        outcome="unavailable",
        reason_code="provider_unavailable",
        query_ref="U1",
        coverage=UnknownCoverage(kind="unknown"),
        records=(),
    )
    admitted = admit(scope, outage, done)
    assert admitted.gathering == "complete"
    assert admitted.evidence.provider.records == ()
    assert admitted.evidence.ingress.records[0].ref == "W1"
    assert admitted.safe_call_summary[1].refs == ("U1",)
    blocked(scope, outage[:2], done, "incomplete")
    blocked(scope, replace_result(outage, 1, reason_code=None), done)
    blocked(scope, replace_result(outage, 1, records=calls[1].result.records), done)


@pytest.mark.parametrize(
    "values",
    [
        {"shutdown_confirmed": False},
        {"process_ok": False},
        {"process_ok": False, "acknowledgment": None},
    ],
)
def test_03_unfinished_turn_never_admits(scope, calls, done, values):
    blocked(scope, calls, change(done, **values), "incomplete")
    blocked(scope, replace_call(calls, 1, scope_id="wrong"), change(done, **values))


def test_03_malformed_success_envelope_is_invalid(scope, calls, done):
    blocked(scope, calls, change(done, envelope_ok=False))


def test_03_missing_pending_and_internal_outage(scope, calls, done):
    for count in range(3):
        blocked(scope, calls[:count], done, "incomplete")
        pending = replace_call(
            calls[: count + 1], count, status="pending", retrieved_at=None, result=None
        )
        blocked(scope, pending, done, "incomplete")
    unavailable = replace_result(
        calls,
        0,
        outcome="unavailable",
        reason_code="internal_unavailable",
        coverage=UnknownCoverage(kind="unknown"),
        records=(),
    )
    blocked(scope, unavailable[:1], done, "incomplete")
    blocked(scope, unavailable, done)


@pytest.mark.parametrize("code", ["EACCES", "ENOENT", "read_failed"])
def test_03_failed_call_never_becomes_u1(scope, calls, done, code):
    failed = replace_call(calls, 1, status="error", result=None, error_code=code)
    for entries in (failed[:2], failed):
        outcome = blocked(scope, entries, done, "incomplete")
        call = outcome.safe_call_summary[1]
        assert call.queried_id == "pid_rotated"
        assert call.error_code == code and not call.refs
        assert "U1" not in outcome.model_dump_json()
        assert code in outcome.diagnostics


def test_04_reject_return_after_earlier_cutoff(scope, calls, done):
    cutoff = scope.as_of.replace(hour=8, minute=45)
    early = change(scope, as_of=cutoff)
    for i, call in enumerate(calls):
        cov = call.result.coverage
        span = (scope.start, cutoff)
        cov = (
            change(cov, requested=span, covered=span)
            if i
            else change(cov, as_of=cutoff)
        )
        calls = replace_result(calls, i, as_of=cutoff, coverage=cov)
    blocked(early, calls, done)
    assert (
        admit(early, replace_result(calls, 1, records=()), done).gathering == "complete"
    )


@pytest.mark.parametrize(
    "source, field",
    [
        (0, "observed_at"),
        (0, "updated_at"),
        (1, "occurred_at"),
        (1, "observed_at"),
        (2, "received_at"),
        (2, "observed_at"),
    ],
)
def test_04_reject_future_time(scope, calls, done, source, field):
    row = change(
        calls[source].result.records[0], **{field: scope.as_of + timedelta(seconds=1)}
    )
    blocked(scope, replace_result(calls, source, records=(row,)), done)


@pytest.mark.parametrize("index", [1, 2])
def test_04_keep_partial_and_unknown_coverage(scope, calls, done, index):
    coverage = calls[index].result.coverage
    end = scope.as_of.replace(hour=8, minute=59)
    for actual in (
        change(coverage, completeness="partial", covered=(scope.start, end)),
        UnknownCoverage(kind="unknown"),
    ):
        result = admit(scope, replace_result(calls, index, coverage=actual), done)
        assert result.gathering == "complete"
        source = result.evidence.provider if index == 1 else result.evidence.ingress
        assert source.coverage == actual
    blocked(
        scope,
        replace_result(
            calls,
            index,
            coverage=change(
                coverage, requested=(scope.start - timedelta(minutes=1), scope.as_of)
            ),
        ),
        done,
    )


@pytest.mark.parametrize("field", ["account", "destination", "family"])
def test_04_reject_widened_ingress_scope(scope, calls, done, field):
    foreign = change(calls[2].result.coverage, **{field: "other"})
    blocked(scope, replace_result(calls, 2, coverage=foreign), done)


@pytest.mark.parametrize("index", [1, 2])
def test_04_collapse_only_exact_duplicates_and_reject_reused_refs(
    scope, calls, done, index
):
    (row,) = calls[index].result.records
    twice = replace_result(calls, index, records=(row, row))
    admitted = admit(scope, twice, done)
    assert admitted == admit(scope, calls, done)
    assert len(twice[index].result.records) == 2
    for other in (change(row, status="other"), change(row, ref="new")):
        blocked(scope, replace_result(calls, index, records=(row, other)), done)
    for ref in ("L1", "LQ1"):
        blocked(
            scope, replace_result(calls, index, records=(change(row, ref=ref),)), done
        )
        blocked(scope, replace_result(calls, index, query_ref=ref), done)


def test_04_distinct_deliveries_same_event(scope, calls, done):
    (first,) = calls[2].result.records
    second = change(first, receipt_id="rc_2", ref="W2")
    actual = admit(scope, replace_result(calls, 2, records=(first, second)), done)
    assert actual.evidence.ingress.records == (first, second)
    reused = change(second, ref=first.ref)
    blocked(scope, replace_result(calls, 2, records=(first, reused)), done)


@pytest.mark.parametrize("field", ["occurred_at", "observed_at"])
def test_04_reject_provider_before_window(scope, calls, done, field):
    (row,) = calls[1].result.records
    early = scope.start - timedelta(microseconds=1)
    changed = change(row, **{field: early})
    blocked(scope, replace_result(calls, 1, records=(changed,)), done)


@pytest.mark.parametrize("unknown", [False, True])
def test_04_provider_window_includes_start_and_preserves_unknown(
    scope, calls, done, unknown
):
    (row,) = calls[1].result.records
    changed = change(
        row, occurred_at=None if unknown else scope.start, observed_at=scope.start
    )
    outcome = admit(scope, replace_result(calls, 1, records=(changed,)), done)
    assert outcome.gathering == "complete"
    assert outcome.evidence.provider.records == (changed,)


def test_04_reject_ingress_before_window(scope, calls, done):
    (row,) = calls[2].result.records
    early = change(row, received_at=scope.start - timedelta(microseconds=1))
    blocked(scope, replace_result(calls, 2, records=(early,)), done)


@pytest.mark.parametrize("index", [0, 1, 2], ids=["internal", "provider", "ingress"])
@pytest.mark.parametrize("field", ["query_ref", "record"])
@pytest.mark.parametrize(
    "unsafe",
    ["W1:log", "W1\n", "A B", "a/b", "_ref", "-ref", "é", "a" * 129],
    ids=[
        "colon",
        "newline",
        "space",
        "path",
        "underscore",
        "hyphen",
        "unicode",
        "long",
    ],
)
def test_04_unsafe_citation_is_never_admitted(scope, calls, done, index, field, unsafe):
    (row,) = calls[index].result.records
    updates = (
        {"query_ref": unsafe}
        if field == "query_ref"
        else {"records": (change(row, ref=unsafe),)}
    )
    outcome = blocked(scope, replace_result(calls, index, **updates), done)
    assert all(unsafe not in call.refs for call in outcome.safe_call_summary)


def test_04_citation_format_is_independent_of_source_prefix(scope, calls, done):
    for i, (query, observation) in enumerate(
        (("7", "x_Snapshot"), ("2" + "y" * 127, "lowercase"), ("log-7", "Z1"))
    ):
        (row,) = calls[i].result.records
        calls = replace_result(
            calls, i, query_ref=query, records=(change(row, ref=observation),)
        )
    outcome = admit(scope, calls, done)
    assert outcome.gathering == "complete"
    assert [call.refs for call in outcome.safe_call_summary] == [
        ("7", "x_Snapshot"),
        ("2" + "y" * 127, "lowercase"),
        ("log-7", "Z1"),
    ]
