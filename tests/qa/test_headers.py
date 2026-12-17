from tests.qa.grader import compare_report, verdict

def test_diagnostic_identity_and_policy():
    header = "Run " + "e"*32 + " | revision B | rules 1 | policy 2"
    assert verdict(compare_report(header, header)) == "PASS"
    assert verdict(compare_report(header, header.replace("policy 2", "policy 4"))) == "FAIL"
    assert verdict(compare_report(header, header.replace("e"*32, "d"*32))) == "FAIL"
    assert verdict(compare_report(header, header + ". The funds arrived.")) == "FAIL"


def test_independent_control_vocabulary():
    report = """The provider reported that the payout failed. [X71]
Ingress recorded the return receipt. Processing remains unverified. [Z2]
Coverage bounds from 2025-03-01 10:02:00 UTC through 2025-03-02 06:23:17 UTC. [Z4]
Receipt log coverage is unknown. [Z4]
Evidence gathering did not complete. No financial verdict.
The payout attempt could not be identified. No financial verdict.
1. Support - Perform a manual review.
2. Support - Clarify the payout attempt.
get_provider_history pid_sample (EACCES)"""
    assert verdict(compare_report(report, report)) == "PASS"
    assert verdict(compare_report(report, report.replace("06:23:17", "06:23:19"))) == "FAIL"
    assert verdict(compare_report(report, report.replace("EACCES", "pending"))) == "FAIL"
    assert verdict(compare_report(report, report.replace(
        "Processing remains unverified.", "The return was processed."))) == "FAIL"


def test_missing_field_on_both_sides_cannot_vanish(tmp_path):
    from tests.qa import campaign, grader
    root = tmp_path / "run"
    campaign.prepare(root, {}, ["fiction"])
    uid = campaign.begin(root, "fiction", "fiction", "offline", ["S01-01"])
    campaign.end(root, uid, {"exit":0})
    scores = grader.grade_sealed(root, campaign.seal(root), lambda r: ({"exit":0},r["observation"]),
                                 required_for=lambda r: ["mandatory"])
    assert scores[0]["status"] == "UNVERIFIED"
