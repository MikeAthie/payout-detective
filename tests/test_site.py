"""Acceptance tests for the public, no-server website."""
from pathlib import Path
import json
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "index.html", "demo/records.js", "demo/site.js", "demo/site.css", "demo/file.svg",
    "demo/Payout-Detective.mp4", "demo/Payout-Detective.en.srt",
    "demo/index.html", "demo/trial.html",
}


def test_site_is_portable_and_starts_at_one_ticket():
    html = (ROOT / "index.html").read_text("utf8")
    assert 'id="openshell"' in html and "Replay investigation" in html
    assert set(re.findall(r'data-case="(\w+)"', html)) == {"A", "F", "B", "denied", "restored"}
    assert re.findall(r'data-proof="(\w+)"', html) == ["A", "denied", "restored"]
    assert 'data-time="59"' in html and 'href="demo/trial.html"' in html
    assert "connect-src 'none'" in html and "synthetic" in html.lower()
    # The only off-site destination is a user-activated link, never a page resource.
    guide = "https://github.com/MikeAthie/payout-detective/blob/main/docs/evidence/Proof.md#check-the-recording-offline"
    assert re.findall(r'(?:src|href)="((?:https?:|/)[^"]+)"', html) == [guide]
    section = html.split('id="openshell"', 1)[1].split('</section>', 1)[0]
    assert f'<a href="{guide}"' in section and 'python demo/verify.py' in section
    assert "## Check the recording offline" in (ROOT / "docs/evidence/Proof.md").read_text("utf8")
    js = (ROOT / "demo/site.js").read_text("utf8")
    assert ".innerHTML" not in js and "fetch(" not in js


def test_visible_recording_matches_public_proof():
    from demo.build_site import checked_script

    script = (ROOT / "demo/records.js").read_text(encoding="utf8")
    assert script == checked_script()
    recordings = json.loads(script.partition(" = ")[2].rstrip(";\n"))
    cases = json.loads((ROOT / "demo/evidence.json").read_text())["runs"]
    assert recordings["runs"] == cases
    assert recordings["benchmark"]["median_ms"] == 34330
    assert [cases[c]["landlock"]["applied"] for c in ("A", "denied", "restored")] == [16, 15, 16]


def test_site_build_allowlist_and_no_overwrite(tmp_path):
    cmd = [sys.executable, "-B", "-m", "demo.build_site", str(tmp_path / "web")]
    out = tmp_path / "web"
    subprocess.run(cmd, check=True, cwd=ROOT)
    assert {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} == FILES
    for name in FILES:
        assert (out / name).read_bytes() == (ROOT / name).read_bytes()
    (out / "index.html").write_text("existing work")
    assert subprocess.run(cmd, cwd=ROOT, capture_output=True).returncode != 0
    assert (out / "index.html").read_text() == "existing work"
