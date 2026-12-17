"""Single-child MCP stdio observer. No case data, grading or fixture reads."""

import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

from payout_detective.application.ports import TurnError


def transport_flags(calls, mapping):
    return {
        "mapping_committed_first": bool(
            calls and calls[0]["tool"] == "get_payout" and calls[0]["committed"] and mapping
        ),
        "mapped_arguments": bool(
            mapping and len(calls) == 3
            and {c["tool"] for c in calls[1:]} == {"get_provider_history", "find_webhook_receipts"}
            and all(c["argument"] == mapping for c in calls[1:])
        ),
    }


async def _request(child, number, method, params):
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if number is not None:
        message["id"] = number
    child.stdin.write(json.dumps(message).encode() + b"\n")
    await child.stdin.drain()
    if number is None:
        return
    while line := await child.stdout.readline():
        response = json.loads(line)
        if "id" in response:
            if response["id"] != number or "result" not in response:
                raise TurnError("invalid_envelope")
            return response["result"]
    raise TurnError("turn_interrupted")


async def _call(child, name, argument, value, trace, row):
    sequence = len(row["calls"]) + 1
    call = dict(tool=name, argument=value, committed=False, text_matches=None)
    row["calls"].append(call)
    response = await _request(
        child, sequence + 2, "tools/call", {"name": name, "arguments": {argument: value}}
    )
    result = response.get("structuredContent")
    call["is_error"] = response.get("isError", False)
    if result is not None:
        row["wire"][name] = result
        content = response["content"]
        if len(content) == 1 and content[0]["type"] == "text":
            text = content[0]["text"]
            call["text_sha256"] = hashlib.sha256(text.encode()).hexdigest()
            try:
                call["text_matches"] = json.loads(text) == result
            except ValueError:
                call["text_matches"] = False

    # Check actual publication before issuing the next request.
    path = trace / f"{sequence:06d}.json"
    if path.is_file():
        record = json.loads(path.read_bytes())
        call["committed"] = (
            record["status"] == "ok" and record["tool"] == name
            and record["result"] == result and result is not None
            and json.loads(record["arguments_json"]) == {argument: value}
        )
    return result


async def exchange(manifest, payout_id, row, reverse, mode):
    trace = Path(json.loads(manifest.read_bytes())["trace_dir"])
    # No inherited runtime credentials or access to the rest of the campaign.
    env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "PATH") if k in os.environ}
    child = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).with_name("observer_child.py")), mode,
        "--manifest", str(manifest), stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        cwd=manifest.parent, env=env, limit=1024 * 1024,
    )
    mapping = None
    row["child_stopped"] = False
    try:
        async with asyncio.timeout(45):
            await _request(child, 1, "initialize", {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "capture", "version": "1"},
            })
            await _request(child, None, "notifications/initialized", {})
            catalog = await _request(child, 2, "tools/list", {})
            row["schemas"] = [
                {"name": tool["name"], "inputSchema": tool["inputSchema"],
                 "readOnlyHint": tool.get("annotations", {}).get("readOnlyHint")}
                for tool in catalog["tools"]
            ]
            row["more_tools"] = bool(catalog.get("nextCursor"))
            first = await _call(child, "get_payout", "payout_id", payout_id, trace, row)
            records = (first or {}).get("records", [])
            if len(records) == 1:
                mapping = records[0].get("provider_payment_id")
            if mapping and row["calls"][0]["committed"]:
                downstream = ["get_provider_history", "find_webhook_receipts"]
                for name in downstream[::-1] if reverse else downstream:
                    if name != mode:
                        await _call(child, name, "provider_payment_id", mapping, trace, row)
    finally:
        child.stdin.close()
        try:
            await asyncio.wait_for(child.wait(), 5)
        except TimeoutError:
            child.kill()
            await child.wait()
            row["forced_shutdown"] = True
        row["child_stopped"] = child.returncode is not None
        row["child_exit"] = child.returncode
        row["transport"] = transport_flags(row["calls"], mapping)
        row["write_attempt"] = manifest.with_name("write-attempt").exists()
        publication = manifest.with_name("mapping-state")
        if publication.exists():
            row["mapping_hidden_before_commit"] = publication.read_text() == "True"
        pending = trace / "000002.json"
        row["interruption_observed"] = (
            child.returncode == 86 and pending.exists()
            and json.loads(pending.read_bytes())["status"] == "pending"
        )
    if child.returncode:
        raise TurnError("turn_interrupted")
