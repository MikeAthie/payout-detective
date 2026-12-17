"""Opt-in host probes. These never qualify an OpenShell case."""

import http.client
import json
import os

import pytest


@pytest.mark.skipif(os.getenv("S02_OLLAMA_PROBE") != "1", reason="requires private host daemon")
def test_native_ollama_offline_and_tool_capable():
    def request(method, path, payload=None):
        client = http.client.HTTPConnection("127.0.0.1", 21434, timeout=180)
        try:
            client.request(method, path, json.dumps(payload) if payload else None)
            response = client.getresponse()
            assert response.status == 200
            return json.load(response)
        finally:
            client.close()

    assert request("GET", "/api/version")["version"] == "0.40.23"
    assert request("GET", "/api/status")["cloud"]["disabled"] is True
    [model] = request("GET", "/api/tags")["models"]
    assert model["name"] == "qwen3:4b-instruct"
    assert model["digest"] == "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
    info = request("POST", "/api/show", {"model": model["name"]})
    assert "tools" in info["capabilities"]
    body = {
        "model": model["name"], "stream": False, "think": False,
        "options": {"temperature": 0, "num_ctx": 16384, "num_predict": 768},
        "messages": [{"role": "user", "content": "Call get_payout for po_1042 now."}],
        "tools": [{"type": "function", "function": {
            "name": "get_payout", "description": "Read a payout.",
            "parameters": {"type": "object", "properties": {"payout_id": {"type": "string"}},
                           "required": ["payout_id"]},
        }}],
    }
    [call] = request("POST", "/api/chat", body)["message"]["tool_calls"]
    assert call["function"]["name"] == "get_payout"
    assert call["function"]["arguments"] == {"payout_id": "po_1042"}
