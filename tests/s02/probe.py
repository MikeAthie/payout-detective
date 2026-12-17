"""Single-process stdio test double for host-only schema and call probes."""

import json
from pathlib import Path
import sys


root = Path(sys.argv[-1]).parent
tools = {
    "get_payout": "payout_id",
    "get_provider_history": "provider_payment_id",
    "find_webhook_receipts": "provider_payment_id",
    "unexpected": "extra",
}
for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    method = request["method"]
    if method == "initialize":
        result = {
            "protocolVersion": request["params"]["protocolVersion"],
            "serverInfo": {"name": "probe", "version": "1"},
            "capabilities": {"tools": {}},
        }
    elif method == "tools/list":
        result = {"tools": [
            {"name": name, "description": "Read " + name, "inputSchema": {
                "type": "object", "properties": {arg: {"type": "string"}},
                "additionalProperties": False, "required": [arg],
            }} for name, arg in tools.items()
        ]}
    elif method == "tools/call":
        params = request["params"]
        name, arguments = params["name"], params["arguments"]
        with (root / "calls").open("a") as file:
            print(json.dumps([name, arguments]), file=file)
        row = {}
        if name == "get_payout":
            row["provider_payment_id"] = (root / "mapping").read_text()
        data = {"outcome": "ok", "records": [row]}
        result = {"content": [{"type": "text", "text": json.dumps(data)}]}
    else:
        result = {}
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
