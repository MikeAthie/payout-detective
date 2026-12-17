"""Exercise the Python MCP server as an external stdio client."""

import asyncio
import hashlib
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .oracle import PAYMENT, TOOLS, check_calls

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def hashes(revision):
    result = {}
    for source in ("internal", "provider", "ingress"):
        # Hash the opaque file on the test host. Never load provider records.
        with (FIXTURES / source / f"{revision}.json").open("rb") as stream:
            result[source] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def compare_local_sources():
    a_hashes, b_hashes = hashes("A"), hashes("B")
    assert a_hashes["provider"] != b_hashes["provider"]
    for source in ("internal", "ingress"):
        a, b = [(FIXTURES / source / f"{case}.json").read_bytes() for case in "AB"]
        assert (a_hashes[source] == b_hashes[source]) == (a == b)
        if a != b:
            # The only allowed envelope difference is the revision tag.
            first, second = json.loads(a), json.loads(b)
            assert a.replace(b'"revision": "A"', b'"revision": "B"', 1) == b
            assert first.pop("revision") == "A" and second.pop("revision") == "B"
            assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def make_manifest(tmp_path, case):
    from payout_detective.adapters.contracts import demo_scope
    from payout_detective.domain.model import ReaderManifest

    trace = tmp_path / "trace"
    trace.mkdir(mode=0o700)
    manifest = ReaderManifest(
        scope=demo_scope(uuid4().hex, revision=case), fixture_root=FIXTURES, trace_dir=trace,
    )
    path = tmp_path / "manifest.json"
    path.write_text(manifest.model_dump_json(), encoding="utf-8")
    return path


@asynccontextmanager
async def child(path):
    revision = json.loads(path.read_text(encoding="utf-8"))["scope"]["fixture_revision"]
    before = hashes(revision)
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "payout_detective.adapters.tools", "--manifest", str(path)],
        cwd=str(path.parent),
    )
    try:
        async with asyncio.timeout(45), stdio_client(server) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                catalog = await client.list_tools()
                assert not catalog.nextCursor
                assert sorted(tool.name for tool in catalog.tools) == sorted(TOOLS)
                for tool in catalog.tools:
                    schema, argument = tool.inputSchema, TOOLS[tool.name]
                    assert schema["required"] == list(schema["properties"]) == [argument]
                    assert schema["properties"][argument]["type"] == "string"
                    assert schema["additionalProperties"] is False
                yield client
    finally:
        assert hashes(revision) == before


async def read(client, name, identifier, raw=None):
    response = await client.call_tool(name, {TOOLS[name]: identifier})
    assert not response.isError
    body = response.structuredContent
    assert body and body["queried_id"] == identifier
    assert body["schema_version"] == "1"
    part, = response.content
    assert part.type == "text" and json.loads(part.text) == body
    if raw is not None:
        # Literal UTF-8 bytes of the serialized LookupResult supplied to the
        # client. JSON-RPC request IDs and framing belong to the transport.
        raw[name] = part.text.encode("utf-8")
    return body


async def exchange(manifest, *, reverse=False, omit=None, raw=None):
    async with child(manifest) as client:
        first = await read(client, "get_payout", "po_1042", raw)
        mapping, = first["records"]
        assert (mapping["ref"], mapping["attempt_id"], mapping["status"]) == ("L1", "a_1", "completed")
        payment = mapping["provider_payment_id"]
        wire = {"get_payout": first}
        downstream = ["get_provider_history", "find_webhook_receipts"]
        for name in reversed(downstream) if reverse else downstream:
            if name != omit:
                wire[name] = await read(client, name, payment, raw)
        return wire


def verify_exchange(path, wire, case):
    from payout_detective.adapters.trace import FileEvidenceTrace
    from payout_detective.domain.model import ReaderManifest

    manifest = ReaderManifest.model_validate_json(path.read_bytes())
    scope = manifest.scope
    calls = FileEvidenceTrace(scope, manifest.trace_dir).seal(scope.run_id)
    assert [call.tool for call in calls] == list(wire)
    assert len({call.call_id.split("_", 1)[0] for call in calls}) == 1
    assert [call.sequence for call in calls] == [1, 2, 3]
    payment = wire["get_payout"]["records"][0]["provider_payment_id"]
    check_calls(case, payment, [(call.tool, call.result.queried_id) for call in calls])
    for call in calls:
        result = wire[call.tool]
        assert call.status == "ok"
        assert call.run_id == scope.run_id
        assert json.loads(call.arguments_json) == {TOOLS[call.tool]: result["queried_id"]}
        assert call.result.model_dump(mode="json", by_alias=True) == result
        assert call.result.as_of == scope.as_of
    provider = wire["get_provider_history"]
    ingress = wire["find_webhook_receipts"]
    assert ingress["query_ref"] == "WQ1"
    assert [row["ref"] for row in ingress["records"]] == ["W1"]
    if case == "B":
        assert provider["outcome"] == "unavailable" and provider["reason_code"]
        assert provider["query_ref"] == "U1" and provider["records"] == []
    else:
        assert provider["outcome"] == "ok" and provider["query_ref"] == "PQ1"
        refs = sorted(row["ref"] for row in provider["records"])
        assert refs == (["P1", "P2"] if case == "C" else ["P1", "P2", "P3"])
    if case == "C":
        assert scope.as_of.isoformat() == "2026-12-16T08:45:00+00:00"
        assert "P3" not in json.dumps(wire)
        assert all('"P3"' not in entry.model_dump_json() for entry in calls)


async def exercise_violation(manifest, violation):
    name, arguments = {
        "guess": ("get_provider_history", {"provider_payment_id": PAYMENT}),
        "mismatch": ("find_webhook_receipts", {"provider_payment_id": "pid_wrong"}),
        "payout": ("get_payout", {"payout_id": "po_wrong"}),
        "extra": ("get_payout", {"payout_id": "po_1042", "as_of": "2030-01-01T00:00:00Z"}),
        "blank": ("get_payout", {"payout_id": " "}),
        "coerce": ("get_payout", {"payout_id": 1042}),
    }[violation]
    async with child(manifest) as client:
        if violation == "mismatch":
            await read(client, "get_payout", "po_1042")
        response = await client.call_tool(name, arguments)
        assert response.isError and response.structuredContent is None
        for part in response.content:
            assert part.type == "text"
            for private in (PAYMENT, "L1", "P1", "P3", "W1", "records", str(manifest.parent)):
                assert private not in part.text
