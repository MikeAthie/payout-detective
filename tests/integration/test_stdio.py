"""Real child, real JSON-RPC transport, no model or network inference."""

import asyncio

import pytest


@pytest.mark.parametrize("case,reverse", [("A", False), ("A", True), ("F", True), ("B", False), ("C", False)])
def test_stdio_and_sealed_trace_agree(tmp_path, case, reverse):
    from .transport import exchange, make_manifest, verify_exchange

    manifest = make_manifest(tmp_path, case)
    wire = asyncio.run(exchange(manifest, reverse=reverse))
    verify_exchange(manifest, wire, case)


@pytest.mark.parametrize("violation", ["guess", "mismatch", "payout", "extra", "blank", "coerce"])
def test_invalid_scope_leaks_no_records(tmp_path, violation):
    from .transport import exercise_violation, make_manifest

    asyncio.run(exercise_violation(make_manifest(tmp_path, "A"), violation))


def test_only_provider_data_changes_in_b():
    from .transport import compare_local_sources

    compare_local_sources()


def test_matching_a_b_wire_bytes(tmp_path):
    from .transport import exchange, make_manifest

    snapshots = {}
    for case in "AB":
        root = tmp_path / case
        root.mkdir()
        snapshots[case] = {}
        asyncio.run(exchange(make_manifest(root, case), raw=snapshots[case]))
    for tool in ("get_payout", "find_webhook_receipts"):
        assert snapshots["A"][tool] == snapshots["B"][tool]
    assert snapshots["A"]["get_provider_history"] != snapshots["B"]["get_provider_history"]
