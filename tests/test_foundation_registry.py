"""Registry tests with a recording writer and reader doubles, independent of S03–S06."""

import asyncio
import io
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from mcp import types

from payout_detective.adapters.contracts import demo_scope
from payout_detective.domain.model import LookupResult, PayoutView, PointCoverage, ReaderManifest, UnknownCoverage


@pytest.fixture
def manifest(tmp_path):
    return ReaderManifest(
        scope=demo_scope("isolated", "F"), fixture_root=tmp_path / "absent", trace_dir=tmp_path,
    )


class Writer:
    def __init__(self):
        self.provider_payment_id = None
        self.calls = []
        self.committed = []

    def execute(self, tool, arguments, read):
        self.calls.append((tool, arguments))
        result = read()
        self.committed.append(result)
        if tool == "get_payout":
            self.provider_payment_id = result.records[0].provider_payment_id
        return result


@pytest.fixture
def writer():
    return Writer()


def stub(monkeypatch, module, **functions):
    monkeypatch.setitem(sys.modules, f"payout_detective.adapters.{module}", SimpleNamespace(**functions))


def test_one_writer_only_reads_selected_source_after_entry(manifest, writer, monkeypatch):
    from payout_detective.adapters.tools import dispatch

    external = "pid_rotated"
    payout = "po_1042"
    scope = manifest.scope
    when = scope.as_of

    def internal(payout_id, *, scope, path):
        assert writer.provider_payment_id is None
        assert len(writer.calls) == 1 and not writer.committed
        assert scope == manifest.scope and path == manifest.fixture_root / "internal" / "F.json"
        view = PayoutView(ref="L1", payment_id=payout_id, provider_payment_id=external,
                          attempt_id="a_1", status="completed", updated_at=when, observed_at=when)
        return LookupResult(schema_version="1", source="internal", query_ref="LQ1",
                            queried_id=payout_id, as_of=when, outcome="ok", reason_code=None,
                            coverage=PointCoverage(kind="point", as_of=when), records=(view,))

    def dependent(provider_payment_id, *, scope, mapped_id, path):
        assert scope == manifest.scope and mapped_id == provider_payment_id == external
        source = "provider" if len(writer.calls) == 2 else "ingress"
        assert path == manifest.fixture_root / source / "F.json"
        return LookupResult(schema_version="1", source=source, query_ref="Q", as_of=when,
                            queried_id=provider_payment_id, outcome="ok", reason_code=None,
                            coverage=UnknownCoverage(kind="unknown"), records=())

    stub(monkeypatch, "payout", get_payout=internal)
    stub(monkeypatch, "provider", get_provider_history=dependent)
    stub(monkeypatch, "receipts", find_webhook_receipts=dependent)
    calls = [
        ("get_payout", {"payout_id": payout}),
        ("get_provider_history", {"provider_payment_id": external}),
        ("find_webhook_receipts", {"provider_payment_id": external}),
    ]
    for name, arguments in calls:
        result = dispatch(manifest, writer, name, arguments)
        assert writer.committed[-1] is result
    assert writer.calls == calls


@pytest.mark.parametrize("name,arguments", [
    ("get_payout", {"payout_id": "po_1042", "cutoff": "extra"}),
    ("get_provider_history", {"provider_payment_id": "   "}),
    ("find_webhook_receipts", {"provider_payment_id": 7}),
    ("retry_payout", {"payout_id": "po_1042"}),
])
def test_trace_before_validation(manifest, writer, name, arguments):
    from payout_detective.adapters.tools import dispatch

    with pytest.raises(ValueError):
        dispatch(manifest, writer, name, arguments)
    assert writer.calls == [(name, arguments)] and not writer.committed


def invoke(server, request):
    return asyncio.run(server.request_handlers[type(request)](request)).root


def test_discovery_has_only_three_read_schemas_and_no_business_calls(manifest, writer):
    from payout_detective.adapters.tools import create_server

    catalog = invoke(create_server(manifest, writer), types.ListToolsRequest(method="tools/list"))
    assert not writer.calls
    assert len(catalog.tools) == 3
    assert {t.name for t in catalog.tools} == {
        "get_payout", "get_provider_history", "find_webhook_receipts",
    }
    for tool in catalog.tools:
        arg = "payout_id" if tool.name == "get_payout" else "provider_payment_id"
        assert tool.inputSchema["required"] == list(tool.inputSchema["properties"]) == [arg]
        assert tool.inputSchema["additionalProperties"] is False
        assert tool.annotations.readOnlyHint is True
        assert tool.outputSchema["type"] == "object"
        assert "pid_" not in tool.model_dump_json()
        assert "po_1042" not in tool.model_dump_json()


def provider_request():
    return types.CallToolRequest(method="tools/call", params=types.CallToolRequestParams(
        name="get_provider_history", arguments={"provider_payment_id": "pid_example"},
    ))


def test_denial_is_sanitized_only_after_trace_and_never_becomes_an_outage(manifest, writer, monkeypatch):
    from payout_detective.adapters.tools import create_server

    def denied(*args, **kwargs):
        raise PermissionError("private/path pid_example")

    stub(monkeypatch, "provider", get_provider_history=denied)
    server = create_server(manifest, writer)
    result = invoke(server, provider_request())
    assert writer.calls == [("get_provider_history", {"provider_payment_id": "pid_example"})]
    assert not writer.committed and result.isError and result.structuredContent is None
    assert all(text not in result.model_dump_json() for text in ("private", "pid_example", "U1"))


def test_valid_outage_matches_writer_and_wire(manifest, writer, monkeypatch):
    from payout_detective.adapters.tools import create_server

    def outage(*args, **kwargs):
        return LookupResult(schema_version="1", source="provider", query_ref="U1",
                            queried_id="pid_example", as_of=manifest.scope.as_of,
                            outcome="unavailable", reason_code="provider_unavailable",
                            coverage=UnknownCoverage(kind="unknown"), records=())

    stub(monkeypatch, "provider", get_provider_history=outage)
    result = invoke(create_server(manifest, writer), provider_request())
    assert not result.isError
    assert result.structuredContent == writer.committed[0].model_dump(mode="json")
    assert json.loads(result.content[0].text) == result.structuredContent


def test_writer_exit_is_fatal(manifest, writer):
    from payout_detective.adapters.tools import create_server

    def failed(*args):
        raise SystemExit(3)

    writer.execute = failed
    with pytest.raises(SystemExit):
        invoke(create_server(manifest, writer), provider_request())


def test_duplicate_arguments_rejected_before_sdk_decoding():
    from payout_detective.adapters.tools import StrictInput

    duplicate = b'{"params":{"arguments":{"payout_id":"one","payout_id":"two"}}}\n'
    stream = StrictInput(io.BytesIO(duplicate), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        stream.readline()


def test_broken_first_trace_write_stops_child_with_stdin_open(tmp_path, manifest):
    """Exercise fatal exit through SDK tasks, not just a direct callback."""
    path = tmp_path / "manifest.json"
    # An ordinary file cannot serve as a directory. No host permissions needed.
    bad_dir = tmp_path / "broken"
    bad_dir.write_bytes(b"")
    path.write_text(manifest.model_copy(update={"trace_dir": bad_dir}).model_dump_json())
    messages = [
        dict(id=1, method="initialize", params=dict(
            protocolVersion="2025-11-25", capabilities={}, clientInfo=dict(name="offline", version="1"),
        )),
        dict(method="notifications/initialized"),
        dict(id=2, method="tools/call", params=dict(
            name="get_payout", arguments={"payout_id": "po_1042"},
        )),
    ]
    command = [sys.executable, "-m", "payout_detective.adapters.tools", "--manifest", str(path)]

    async def exercise():
        child = await asyncio.create_subprocess_exec(
            *command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=tmp_path,
        )

        async def send(message):
            child.stdin.write((json.dumps(dict(jsonrpc="2.0", **message)) + "\n").encode())
            await child.stdin.drain()

        try:
            async with asyncio.timeout(12):
                await send(messages[0])
                # Observe the handshake before the fatal call can interrupt stdout.
                hello = json.loads(await child.stdout.readline())
                assert hello["id"] == 1 and "serverInfo" in hello["result"]
                await send(messages[1])
                await send(messages[2])
                assert await child.wait() != 0
                out, err = await child.communicate()
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()
        assert b'"records"' not in out
        assert str(tmp_path).encode() not in out + err
        assert b"Traceback" not in err

    asyncio.run(exercise())
