"""One local stdio child. Discovery has no evidence or trace side effects."""

import argparse
import os
import sys
from io import TextIOWrapper
from pathlib import Path
from typing import Any

import anyio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from payout_detective.adapters.contracts import PayoutArgs, ProviderArgs, check_json, parse_json
from payout_detective.application.ports import TraceWriter
from payout_detective.domain.model import LookupResult, ReaderManifest


def dispatch(
    manifest: ReaderManifest, writer: TraceWriter, tool: str, arguments: dict[str, Any],
) -> LookupResult:
    """Give the writer the original arguments, even on validation or reader failure."""
    scope = manifest.scope
    root = manifest.fixture_root
    filename = f"{scope.fixture_revision}.json"

    def read() -> LookupResult:
        if tool == "get_payout":
            payout = PayoutArgs.model_validate(arguments)
            from payout_detective.adapters.payout import get_payout

            return get_payout(payout.payout_id, scope=scope, path=root / "internal" / filename)
        if tool == "get_provider_history":
            history = ProviderArgs.model_validate(arguments)
            from payout_detective.adapters.provider import get_provider_history

            return get_provider_history(
                history.provider_payment_id, scope=scope, path=root / "provider" / filename,
                mapped_id=writer.provider_payment_id,
            )
        if tool == "find_webhook_receipts":
            receipts = ProviderArgs.model_validate(arguments)
            from payout_detective.adapters.receipts import find_webhook_receipts

            return find_webhook_receipts(
                receipts.provider_payment_id, scope=scope, path=root / "ingress" / filename,
                mapped_id=writer.provider_payment_id,
            )
        raise ValueError("unexpected tool")

    return writer.execute(tool, arguments, read)


def create_server(manifest: ReaderManifest, writer: TraceWriter) -> Server:
    server = Server("payout-detective")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name=name,
                description=description,
                inputSchema=args.model_json_schema(),
                outputSchema=LookupResult.model_json_schema(mode="serialization"),
                annotations=types.ToolAnnotations(readOnlyHint=True, openWorldHint=False),
            )
            for name, args, description in (
                ("get_payout", PayoutArgs, "Resolve the internal payout and its payment attempt."),
                ("get_provider_history", ProviderArgs, "Read events for the resolved provider payment."),
                ("find_webhook_receipts", ProviderArgs, "Search ingress for the resolved provider payment."),
            )
        ]

    # Validate inside dispatch so rejected calls also leave a trace. No await
    # between entry and commit. A fatal writer exit must terminate the child.
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        try:
            result = dispatch(manifest, writer, name, arguments)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=result.model_dump_json())],
                structuredContent=result.model_dump(mode="json"),
            )
        except Exception:
            # Never send the reader's exception text, private path or arguments to a model.
            return types.CallToolResult(
                isError=True, content=[types.TextContent(type="text", text="Lookup failed.")],
            )

    return server


class StrictInput(TextIOWrapper):
    """Fail closed on ambiguous JSON before the SDK turns arguments into a dict."""

    def readline(self, size: int = -1) -> str:
        line = super().readline(size)
        if line:
            check_json(line)
        return line


async def _serve(manifest: ReaderManifest) -> None:
    from payout_detective.adapters.trace import TraceWriteError, TraceWriter as FileTraceWriter

    class StdioWriter(FileTraceWriter):
        def execute(self, tool, arguments, read) -> LookupResult:
            try:
                return super().execute(tool, arguments, read)
            except TraceWriteError:
                # Only the standalone child takes this path. The SDK waits for
                # stdin on cancellation, but the parent is waiting for a reply.
                # Leave the failed publication untouched and signal EOF now.
                os._exit(1)

    writer = StdioWriter(manifest.scope, manifest.trace_dir)
    server = create_server(manifest, writer)
    stdin = anyio.wrap_file(StrictInput(sys.stdin.buffer, encoding="utf-8"))
    async with stdio_server(stdin=stdin) as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


def main() -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = parse_json(ReaderManifest, args.manifest.read_bytes())
        anyio.run(_serve, manifest)
    except Exception:
        print("Evidence server failed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
