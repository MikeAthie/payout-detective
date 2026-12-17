import pytest

from tests.qa import overview


def sample():
    return dict(
        campaign_sha256="1" * 64,
        answer_sha256="2" * 64,
        issues=[],
        status="FAIL",
        controls={"checks": {}},
        demo={"status": "UNVERIFIED"},
        timings={},
        index={},
        attempts=[
            dict(
                id="a.001",
                slot="a",
                mode="offline",
                status="FAIL",
                evidence="offline/attempts/a.001.json",
                rows=[
                    dict(check="owner", status="PASS", actual="large match"),
                    dict(check="credit", status="FAIL", actual="</script><img>"),
                    dict(check="ref", status="UNVERIFIED", reason="missing observation"),
                ],
            )
        ],
    )


def test_overview_links_frozen_data_and_retains_counts_and_discrepancies():
    result = sample()
    data = overview.project(result)
    assert data["counts"] == {"PASS": 1, "FAIL": 1, "UNVERIFIED": 1}
    assert len(data["attempts"][0]["rows"]) == 2
    assert len(result["attempts"][0]["rows"]) == 3
    rendered = overview.render("blind", result, None)
    assert "</script><img>" not in rendered and "large match" not in rendered
    assert "offline/attempts/a.001.json" in rendered and "missing observation" in rendered
    assert "Payout Detective" in rendered and "https://" not in rendered


def test_different_key_or_campaign_cannot_be_combined():
    source = sample()
    retest = dict(
        original_sha256=source["campaign_sha256"],
        answer_sha256=source["answer_sha256"],
        attempts=[],
        attempt_id_checks={"PASS": 2},
        controls={},
        campaign_sha256="4" * 64,
    )
    assert "attempt_id_checks" in overview.render("run", source, retest)
    for k in ["original_sha256", "answer_sha256"]:
        with pytest.raises(ValueError):
            overview.render("run", source, dict(retest, **{k: "9" * 64}))


def test_evidence_links_confined_to_sibling_dataset():
    for path in ["../other", "https://example.org", "live/attempts/../../x.json"]:
        data = sample()
        data["attempts"][0]["evidence"] = path
        with pytest.raises(ValueError):
            overview.render("run", data, None)
