import pytest


@pytest.mark.parametrize("case", ["A", "F", "B", "C", "D", "E", "G", "H-gather", "H-explain"])
def test_investigation(case, tmp_path):
    from .offline import run_case

    run_case(case, tmp_path)


@pytest.mark.parametrize("omitted", ["get_provider_history", "find_webhook_receipts"])
def test_incomplete_even_with_done(omitted, tmp_path):
    from .offline import run_case

    run_case("A", tmp_path, omit=omitted)


@pytest.mark.parametrize("mutation", ["evaluator", "renderer"])
def test_false_paid_at_one_boundary(tmp_path, monkeypatch, mutation):
    from .offline import inject_paid, run_case

    # First prove the same chain passes unchanged. Catch only our specific
    # oracle failure, never arbitrary application or infrastructure failures.
    run_case("A", tmp_path / "control")
    observed = inject_paid(monkeypatch, mutation)
    with pytest.raises(AssertionError, match="provider_outcome" if mutation == "evaluator" else "unsafe terminal"):
        run_case("A", tmp_path / "mutated")
    assert observed == [mutation]


def test_two_consecutive_runs_do_not_share_results(tmp_path):
    from .offline import run_case

    a, first = run_case("A", tmp_path)
    b, second = run_case("B", tmp_path)
    assert a["run_id"] != b["run_id"]
    assert first and second and first != second
    assert a["assessment"]["findings"] != b["assessment"]["findings"]
