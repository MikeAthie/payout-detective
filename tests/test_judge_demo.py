"""Offline acceptance tests for the self-contained judge view."""
import json
from pathlib import Path
import re
import shutil
import subprocess

DEMO = Path(__file__).resolve().parents[1] / "demo"


def page():
    return (DEMO / "index.html").read_text(encoding="utf-8")


def test_five_cases_bound_to_same_checked_capture():
    html = page()
    body = html.split('<script id="capture" type="application/json">', 1)[1].split("</script>", 1)[0]
    source = json.loads((DEMO / "evidence.json").read_text(encoding="utf-8"))
    assert json.loads(body) == source
    assert set(re.findall(r'data-case="(\w+)"', html)) == set(source["runs"])
    assert set(source["runs"]) == {"A", "F", "B", "denied", "restored"}


def test_replay_does_not_contact_any_service():
    html = page()
    assert "default-src 'none'" in html and "connect-src 'none'" in html
    assert "Offline replay" in html and "Synthetic" in html
    assert not re.search(r'(?:src|href)="(?:https?:)?//', html)
    assert ".innerHTML" not in html
    assert "openshell/qualify.py" in html and "Local import" in html


def test_outage_and_denial_have_distinct_handoffs():
    html = page()
    assert "EACCES" in html and "U1" in html
    assert "Manual review" in html and "Recheck the provider" in html
    assert "0 tools" in html and "Explanation skipped" in html
    # Exercise the same scenario projection and launcher import checks when Node
    # is present. The public Python suite remains usable without a JS runtime.
    if node := shutil.which("node"):
        model = html.split('<script id="model">', 1)[1].split("</script>", 1)[0]
        script = model + r"""
const assert = require('node:assert/strict')
const runs = JSON.parse(require('node:fs').readFileSync('evidence.json', 'utf8')).runs
for (const key of Object.keys(runs)) {
  const c = runs[key], v = project(c)
  assert.equal(v.blocked, key === 'denied')
  assert.equal(v.outage, key === 'B')
  assert.equal(v.events.length, v.blocked ? 0 : v.outage ? 2 : 5)
  assert.equal(c.calls[1].queried_id, c.calls[2].queried_id)
  const raw = {
    case: key === 'denied' ? 'restricted' : key, result: {
      ...c, safe_call_summary:c.calls, payout_id:'po_1042'
    }, stdout:c.note, probe:c.probe, landlock:c.landlock, policy_hash:c.policy_hash,
    exit_code:c.exit_code, cleanup:true, reader_network_denied:true, probe_only:false
  }
  assert.equal(checkedImport(raw, key), c.note)
  // Real launches include a fresh run header, removed in the public extract.
  const withHeader = {
    ...raw,
    result:{...raw.result, run_id:'local_check', rules_version:'1', policy_version:'1'},
    stdout:c.note.replace('\n', '\nRun local_check  |  revision ' + c.fixture_revision + '  |  rules 1  |  policy 1\n')
  }
  assert.equal(checkedImport(withHeader, key), withHeader.stdout)
  assert.throws(() => checkedImport({...withHeader, stdout:withHeader.stdout.replace('revision ', 'revision X')}, key))
  assert.throws(() => checkedImport({...raw, cleanup:false}, key))
  assert.throws(() => checkedImport({...raw, case:'network'}, key))
  assert.throws(() => checkedImport({...raw, exit_code:4}, key))
  assert.throws(() => checkedImport({...raw, stdout:'malformed'}, key))
  if (key === 'A' || key === 'F') {
    const other = key === 'A' ? 'F' : 'A'
    // Changing a label must never convert a baseline into a rotated-ID result.
    assert.throws(() => checkedImport({...raw, case:other}, other))
    // Both downstream arguments and the text can agree on the wrong ID.
    const swapped = JSON.parse(JSON.stringify(raw).replaceAll(c.calls[1].queried_id, runs[other].calls[1].queried_id))
    assert.throws(() => checkedImport(swapped, key))
  }
  function reject(change) {
    const copy = JSON.parse(JSON.stringify(raw))
    change(copy)
    assert.throws(() => checkedImport(copy, key))
  }
  reject(x => x.result.fixture_revision = 'X')
  reject(x => x.result.safe_call_summary[2].refs = [])
  reject(x => x.result.safe_call_summary[1].refs.push('X1'))
  reject(x => x.result.route.primary = 'Another team')
  reject(x => x.result.route.checks = [])
  reject(x => x.probe.write_error = 0)
  reject(x => x.probe.sha256 = 'bad')
  reject(x => x.landlock.abi = 1)
  reject(x => x.policy_hash = 'other')
  reject(x => x.stdout = x.stdout.replace('Next checks for', 'Unrelated'))
  assert.equal(checkedImport({...raw, landlock:{...raw.landlock, abi:5}}, key), c.note)
  if (key === 'A') {
    const reordered = c.note.replace(/Findings\n([^\n]+)\n([^\n]+)/, 'Findings\n$2\n$1')
      .replace('\nKeep the ticket', '\nPossible explanation\nA missed update could explain the discrepancy. The cause is unknown.\n\nKeep the ticket')
    const variation = {...raw, result:{...raw.result, explanation:{hypothesis:'missed_update_possible'}}, stdout:reordered}
    assert.notEqual(reordered, c.note)
    assert.equal(checkedImport(variation, key), reordered)
    assert.throws(() => checkedImport({...variation, stdout:reordered.replace('missed update', 'fabricated cause')}, key))
  }
}
"""
        subprocess.run([node, "-"], input=script.encode(), cwd=DEMO, check=True)
