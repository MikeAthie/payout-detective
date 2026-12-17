"""W3 admission probes. Every change is made on disposable synthetic copies."""
import json
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from payout_detective.adapters import trace
from payout_detective.adapters.contracts import demo_scope
from payout_detective.adapters.payout import get_payout

from . import observed_stdio as stdio
from .runner import run_case

CASES = {}


def _register(slugs, ids):
    for slug in slugs.split():
        CASES["adm-" + slug] = ids.split()


_register("forward reverse write-initial write-replace", "S06-01")
_register("missing", "S03-03 S06-02 S08-01")
_register("ambiguous", "S01-02 S03-03 S06-02 S08-01")
_register("missing-extra ambiguous-extra", "S03-03 S06-02 S08-01")
_register("internal-offline", "S08-01")
_register("at-internal late-internal", "S03-05")
_register("bad-payout bad-cutoff bad-blank bad-type", "S03-04 S06-01")
_register("bad-guess bad-id", "S04-04 S06-01")
_register("bad-repeat", "S06-01")
_register("receipt-account receipt-endpoint receipt-family receipt-payment "
          "receipt-event receipt-future receipt-boundary receipt-repeat", "S05-05")
_register("trace-stale trace-scope trace-revision trace-gap trace-file trace-duplicate-key "
          "trace-malformed trace-naive trace-interval trace-blank trace-type trace-extra "
          "trace-with-records trace-no-reason", "S06-01 S08-01")
_register("trace-future trace-identical trace-conflict trace-citation partial", "S06-04")


def _fixture(slug, root, fixtures):
    """Use opaque copies for provider history. Its contents stay with its reader."""
    if slug.startswith("receipt-"):
        revision, source = "E", "ingress"
    elif slug in ("missing", "missing-extra", "ambiguous", "ambiguous-extra",
                  "late-internal", "at-internal", "internal-offline"):
        revision, source = "A", "internal"
    else:
        revision = {"trace-future": "C", "partial": "D", "trace-no-reason": "B",
                    "trace-with-records": "B"}.get(slug, "A")
        return revision, fixtures

    for folder in ("provider", "ingress", "internal"):
        (root / folder).mkdir(parents=True)
        rel = Path(folder) / f"{revision}.json"
        shutil.copyfile(fixtures / rel, root / rel)
    target = root / source / f"{revision}.json"
    data = json.loads(target.read_bytes())
    rows = data["records"]
    if slug in ("missing", "missing-extra", "internal-offline"):
        rows.clear()
        data["available"] = slug != "internal-offline"
    elif slug.startswith("ambiguous"):
        rows.append(dict(rows[0], ref="L2", attempt_id="a_2", provider_payment_id="pid_second"))
    elif slug in ("at-internal", "late-internal"):
        rows[0]["observed_at"] = "2026-12-16T10:00:0" + ("0Z" if slug == "at-internal" else "1Z")
    elif slug == "receipt-repeat":
        rows.append(dict(rows[-1], ref="W3", receipt_id="rc_3"))
    else:
        field, value = {
            "receipt-account": ("account", "acct_other"),
            "receipt-endpoint": ("destination", "wh_other"),
            "receipt-family": ("family", "other_event"),
            "receipt-payment": ("payment_id", "pid_other"),
            "receipt-event": ("event_id", "ev_other"),
            "receipt-future": ("observed_at", "2026-12-16T10:00:01Z"),
            "receipt-boundary": ("observed_at", "2026-12-16T10:00:00Z"),
        }[slug]
        rows[-1][field] = value
    target.write_text(json.dumps(data), encoding="utf-8")
    return revision, root


def _write_fault(slug, root, fixtures):
    """Fail the initial pending publication or interrupt the final atomic swap."""
    scope = demo_scope(uuid4().hex)
    writer = trace.TraceWriter(scope, root)
    write, replace = trace._write_new, trace.os.replace
    stopped = False

    def inject_write(path, data):
        if slug == "write-initial" and path.suffix == ".tmp":
            raise OSError("pending record could not be written")
        return write(path, data)

    def inject_replace(source, dest):
        if slug == "write-replace" and dest.exists():
            raise OSError("interrupted at replace")
        return replace(source, dest)

    with patch.object(trace, "_write_new", inject_write), patch.object(trace.os, "replace", inject_replace):
        try:
            writer.execute("get_payout", {"payout_id": scope.payout_id}, lambda: get_payout(
                scope.payout_id, scope=scope, path=fixtures / "internal/A.json"
            ))
        except trace.TraceWriteError:
            stopped = True
    snapshot = trace.FileEvidenceTrace(scope, root).seal(scope.run_id)
    return dict(writer_stopped=stopped, mapping_hidden=writer.provider_payment_id is None,
                temp_present=(root / "000001.tmp").exists(),
                sealed_status=[call.status for call in snapshot], result=None, report="", exit=None)


class _CorruptCopy:
    """Substitute a trace copy after the child stops, at the coordinator's seal boundary."""

    def __init__(self, slug):
        self.slug = slug
        self.proof = {}
        # Stop once the deliberately wrong ID has reached the provider.
        self.mode = "find_webhook_receipts" if slug == "bad-id" else ""

    def before_seal(self, manifest):
        if not self.slug.startswith("trace-"):
            return
        directory = Path(json.loads(manifest.read_bytes())["trace_dir"])
        previous = directory.with_name("original")
        directory.rename(previous)
        shutil.copytree(previous, directory)
        original = (previous / "000002.json").read_bytes()
        path = directory / "000002.json"
        call = json.loads(original)
        result = call["result"]
        records = result["records"]
        slug = self.slug
        if slug == "trace-file":
            (directory / "foreign.txt").touch()
        elif slug == "trace-gap":
            path.rename(directory / "000004.json")
        elif slug == "trace-duplicate-key":
            path.write_bytes(b'{"status":"ok",' + original[1:])
        elif slug == "trace-malformed":
            path.write_bytes(original[:-1])
        else:
            if slug == "trace-future":
                records.append(dict(records[-1], ref="P3", event_id="ev_3",
                                    status="cancelled", statusDetails="payment_returned",
                                    occurred_at="2026-12-16T09:00:00Z", observed_at="2026-12-16T09:00:00Z"))
            elif slug == "trace-identical":
                records.append(dict(records[0]))
            elif slug == "trace-conflict":
                records.append(dict(records[0], status="different"))
            elif slug == "trace-citation":
                records[0]["ref"] = "L1"
            elif slug == "trace-stale":
                call["run_id"] = uuid4().hex
            elif slug == "trace-scope":
                call["scope_id"] = "other"
            elif slug == "trace-revision":
                call["fixture_revision"] = "E"
            elif slug == "trace-naive":
                call["started_at"] = "2026-12-16T10:00:00"
            elif slug == "trace-interval":
                result["coverage"]["covered"].reverse()
            elif slug == "trace-blank":
                result["queried_id"] = " "
            elif slug == "trace-type":
                call["sequence"] = "2"
            elif slug == "trace-extra":
                result["extra"] = True
            elif slug == "trace-no-reason":
                result["reason_code"] = None
            elif slug == "trace-with-records":
                records.append(dict(ref="P0", event_id="ev_0", payment_id=result["queried_id"],
                                    status="other", statusDetails=None, occurred_at=None,
                                    observed_at="2026-12-15T09:00:00Z"))
            else:
                raise ValueError("unknown trace fault")
            path.write_text(json.dumps(call), encoding="utf-8")
        changed = path.read_bytes() if path.exists() else b""
        self.proof = dict(
            original_preserved=(previous / "000002.json").read_bytes() == original,
            original_record_digest=sha256(original).hexdigest(),
            trace_changed=changed != original or (directory / "foreign.txt").exists(),
            mutated_trace_has_p3=b'"P3"' in changed,
        )


def _challenge(slug, proof):
    """Send one bad MCP request in the same real child. Never retain error text."""
    real_call = stdio._call

    async def call(child, name, argument, value, directory, row):
        first = name == "get_payout"
        if slug in ("missing-extra", "ambiguous-extra") or slug == "bad-repeat":
            result = await real_call(child, name, argument, value, directory, row)
            if not first:
                return result
            tool, args = ("get_payout", {"payout_id": value}) if slug == "bad-repeat" else (
                "get_provider_history", {"provider_payment_id": "pid_7K2M"})
        elif slug == "bad-id":
            if name != "get_provider_history":
                return await real_call(child, name, argument, value, directory, row)
            tool, args = name, {argument: "pid_wrong"}
        else:
            tool, args = {
                "bad-guess": ("get_provider_history", {"provider_payment_id": "pid_7K2M"}),
                "bad-blank": (name, {argument: " "}),
                "bad-type": (name, {argument: 1042}),
                "bad-payout": (name, {argument: "po_other"}),
                "bad-cutoff": (name, {argument: value, "as_of": "2026-12-16T10:00:00Z"}),
            }[slug]
        proof.update(sent=True, tool=tool)
        response = await stdio._request(child, len(row["calls"]) + 3, "tools/call",
                                        {"name": tool, "arguments": args})
        body = response.get("structuredContent")
        rendered = json.dumps(response.get("content", []))
        proof.update(is_error=response.get("isError", False),
                     records_exposed=bool((body or {}).get("records")) or any(
                         x in rendered for x in ('"records"', "L1", "P1", "P2", "P3", "pid_second")))
        row["calls"].append(dict(tool=tool, argument=next(iter(args.values())), committed=False,
                                 text_matches=None, is_error=proof["is_error"]))
        return None

    return call


def capture(name, tmp_path, fixtures):
    """Run one P04 observation. Grading remains independent and offline."""
    if name not in CASES:
        raise KeyError(name)
    slug = name.removeprefix("adm-")
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    fixtures = Path(fixtures).resolve()
    with TemporaryDirectory(dir=tmp_path) as work:
        root = Path(work)
        if slug.startswith("write-"):
            row = _write_fault(slug, root / "trace", fixtures)
        else:
            revision, source = _fixture(slug, root / "copies", fixtures)
            fault = _CorruptCopy(slug)
            challenge = {}
            challenge_call = slug.startswith("bad-") or slug in ("missing-extra", "ambiguous-extra")
            send = _challenge(slug, challenge) if challenge_call else stdio._call
            with patch.object(stdio, "_call", send):
                row = run_case(revision, root, fixtures=source, reverse=slug == "reverse", fault=fault)
            row.update(fault.proof)
            if challenge:
                row["challenge"] = challenge
            row["wire_has_p3"] = '"P3"' in json.dumps(row["wire"])
    row["cleanup"] = row.get("cleanup", True) and not root.exists()
    row["subcase"] = name
    return row
