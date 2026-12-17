"""Loopback-only Ollama relay. Log schema metadata, never messages or responses."""

import argparse
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import http.client
import http.server
import json
import re

MODEL = "qwen3:4b-instruct"
DIGEST = "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
SCHEMAS = {
    "evidence__get_payout": "payout_id",
    "evidence__get_provider_history": "provider_payment_id",
    "evidence__find_webhook_receipts": "provider_payment_id",
}


class InventoryError(ValueError):
    """Only constant stage names may cross the recording boundary."""


def explanation_data(body):
    for part in body.get("messages", []):
        content = part.get("content")
        if part.get("role") == "user" and isinstance(content, str) and '"turn_token"' in content:
            return json.loads(content.splitlines()[-1])
    return {}


def model_request(body):
    if body.get("tools"):
        return body
    # S09 supplies the eligible vocabulary and independently validates the response.
    string = {"type": "string"}
    strings = {"type": "array", "items": string}
    link = {"type": "array", "minItems": 3, "maxItems": 3,
            "prefixItems": [string, string, strings]}
    finding = {"type": "string", "enum": [
        "internal_status", "provider_outcome", "status_mismatch", "return_receipt",
        "beneficiary_credit", "merchant_recredit",
    ]}
    hypothesis = {"type": "string", "enum": [
        "none", "missed_update_possible", "processing_delay_possible",
    ]}
    # Bind only the host's current 128-bit correlation field, never the answer.
    context = explanation_data(body)
    choices = context.get("allowed_hypotheses")
    if choices is not None:
        if choices not in (["none"], ["none", "missed_update_possible"],
                           ["none", "processing_delay_possible"]):
            raise InventoryError("hypothesis_set")
        hypothesis["enum"] = choices
    token = context.get("turn_token")
    correlation = string
    if isinstance(token, str) and re.fullmatch(r"[0-9a-f]{32}", token):
        correlation = {"type": "string", "enum": [token]}
    props = {
        "turn_token": correlation, "emphasis": {"type": "array", "items": finding},
        "hypothesis": hypothesis, "links": {"type": "array", "items": link},
    }
    return {**body, "format": {"type": "object", "properties": props,
                               "required": list(props), "additionalProperties": False}}


def inventory(body):
    serialized = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(serialized.encode()).hexdigest()
    messages = body["messages"]
    tools = body.get("tools", [])
    initial = not any(m["role"] in ("assistant", "tool") for m in messages)
    text = "\n".join(str(m["content"]) for m in messages)
    if body["model"] != MODEL or not isinstance(tools, list):
        raise InventoryError("model")
    if re.search(r"Working directory:|/sandbox/|/evidence/|[A-Za-z]:\\Users\\|\.handoff", text):
        raise InventoryError("private_path")
    proof = {}
    if tools:
        if initial:
            # Hash everything the model receives, including every schema and default.
            users = [m["content"] for m in messages if m["role"] == "user"]
            if not users or not all(isinstance(msg, str) for msg in users):
                raise InventoryError("user_message")
            found = [(match, msg) for msg in users
                     for match in re.findall(r"\bpo_[A-Za-z0-9_-]+\b", msg)]
            if len(found) != 1:
                raise InventoryError("payout_id")
            if re.search(
                r"pid_|fixture_revision|\b(?:case|scenario|revision) [A-H]\b|"
                r"\b(?:P\d+|WQ?\d+|L\d+|U\d+|F\d\d|R\d\d|paid|returned|payment_returned)\b|"
                r"compare_delivery|recheck_provider|missed_update_possible|"
                r"[/\\](?:private|sandbox|evidence|tmp|home|users|fixtures|trace)[/\\]|"
                r"\.handoff|manifest\.json|trace_dir|expected_answer",
                serialized, re.IGNORECASE,
            ):
                raise InventoryError("preload")
            payout_id, analyst = found[0]
            # Exact UTC envelope observed on agent exec. The model still sees
            # the complete input and request_sha256 binds every original byte of text.
            analyst = re.sub(
                r"^\[(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC\] ",
                "", analyst, count=1,
            )
            proof = {"payout_id": payout_id, "initial_leaks": [],
                     "analyst_sha256": hashlib.sha256(analyst.encode()).hexdigest(),
                     "prompt_sha256": digest}
        if len(tools) != 3 or {t["function"]["name"] for t in tools} != set(SCHEMAS):
            raise InventoryError("tool_names")
        for tool in tools:
            fn = tool["function"]
            arg, params = SCHEMAS[fn["name"]], fn["parameters"]
            if (tool["type"] != "function" or params["type"] != "object"
                    or list(params["properties"]) != [arg] or params["required"] != [arg]
                    or params["properties"][arg]["type"] != "string"):
                raise InventoryError("tool_args")
    elif "turn_token" not in text or not initial:
        raise InventoryError("missing_tools")
    schemas = json.dumps(tools, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        "schemas_sha256": hashlib.sha256(schemas.encode()).hexdigest(),
        "at": datetime.now(timezone.utc).isoformat(), "model": MODEL, "digest": DIGEST,
        "initial": initial, "phase": "gather" if tools else "explain",
        "tool_count": len(tools), "schemas": SCHEMAS if tools else {},
        "prompt_sha256": None, "request_sha256": digest, **proof,
    }


def upstream(method, path, payload=None):
    connection = http.client.HTTPConnection("127.0.0.1", 21434, timeout=180)
    try:
        connection.request(method, path, payload, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise InventoryError("upstream")
        return response.read()
    finally:
        connection.close()


def check_daemon():
    if not json.loads(upstream("GET", "/api/status"))["cloud"]["disabled"]:
        raise InventoryError("cloud")
    [model] = json.loads(upstream("GET", "/api/tags"))["models"]
    if model["name"] != MODEL or model["digest"] != DIGEST:
        raise InventoryError("digest")


def allowed_header(value):
    # OpenClaw can include a built-in non-secret local marker, even with authHeader off.
    # No inbound headers are forwarded to the daemon.
    return value in (None, "Bearer ollama-local")


def log_inventory(body, path):
    event = json.dumps(inventory(body))
    if path is None:
        print(event, flush=True)
    else:
        with path.open("a", encoding="utf-8") as file:
            print(event, file=file)


def explanation_stage(body, response):
    """Describe link shape only. The untouched response still goes to S09."""
    try:
        data = explanation_data(body)
        chunks = [json.loads(line) for line in response.splitlines() if line.strip()]
        plan = json.loads("".join(chunk["message"]["content"] for chunk in chunks))
        links = plan["links"]
        menu = {row["check_id"]: row["finding_id"] for row in data.get("evidence_menu", [])}
        checks = menu or data.get("checks", [])
        if len(links) != len(checks):
            return "check_count"
        for link in links:
            if not isinstance(link, list) or len(link) != 3 or not isinstance(link[2], list):
                return "link_shape"
            check, finding, refs = link
            if check not in checks:
                return "check_name"
            if menu and finding != menu[check]:
                return "finding_link"
            if finding not in data["findings"]:
                return "finding_name"
            expected = data["findings"][finding]["refs"]
            if len(refs) != len(expected):
                return "refs_length"
            if sorted(refs) != sorted(expected):
                return "refs_content"
        return "matched_refs"
    except (StopIteration, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
        return "plan_format"


class Recorder(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle_request(self):
        if not allowed_header(self.headers.get("Authorization")) or self.headers.get("Origin"):
            self.send_error(403)
            return
        try:
            if self.command == "GET" and self.path == "/api/tags":
                payload = None
            elif self.command == "POST" and self.path in ("/api/show", "/api/chat"):
                length = int(self.headers["Content-Length"])
                if not 0 < length < 2_000_000:
                    raise InventoryError("length")
                body = json.loads(self.rfile.read(length))
                if body.get("model", body.get("name")) != MODEL:
                    raise InventoryError("model")
                if self.path == "/api/chat":
                    check_daemon()
                    body = model_request(body)
                    log_inventory(body, self.server.inventory_path)
                payload = json.dumps(body).encode()
            else:
                self.send_error(404)
                return
            reply = upstream(self.command, self.path, payload)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
            reason = str(error) if isinstance(error, InventoryError) else "wire_format"
            path = self.server.inventory_path
            if path is not None:
                with path.with_suffix(".errors.jsonl").open("a", encoding="utf-8") as file:
                    print(json.dumps({"at": datetime.now(timezone.utc).isoformat(),
                                      "reason": reason}), file=file)
            self.send_error(400)
            return
        except (OSError, http.client.HTTPException):
            self.send_error(502)
            return
        path = self.server.inventory_path
        if path is not None and self.path == "/api/chat" and not body.get("tools"):
            stage = explanation_stage(body, reply)
            with path.with_suffix(".stages.jsonl").open("a", encoding="utf-8") as file:
                print(json.dumps({"at": datetime.now(timezone.utc).isoformat(),
                                  "stage": stage}), file=file)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson" if self.path == "/api/chat"
                         else "application/json")
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    do_GET = do_POST = handle_request


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", type=Path)
    options = parser.parse_args()
    check_daemon()
    with http.server.ThreadingHTTPServer(("127.0.0.1", 11434), Recorder) as server:
        server.inventory_path = options.log
        server.serve_forever()
