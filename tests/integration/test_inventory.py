from pathlib import Path


def test_all_acceptance_ids_have_a_unique_owner():
    from .inventory import CRITERIA, documented_ids

    spec = Path(__file__).resolve().parents[2] / "docs/planning/acceptance.md"
    actual = documented_ids(spec.read_text(encoding="utf-8"))
    assert len(set(actual)) == len(actual) == 52
    assert sorted(CRITERIA) == sorted(actual)
    assert sum(key.startswith("S") for key in CRITERIA) == 46
    assert sum(key.startswith("OS") for key in CRITERIA) == 6
