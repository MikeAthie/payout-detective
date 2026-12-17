"""Host-side sanitized, fail-closed model inventory recorder."""

import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "record", Path(__file__).resolve().parents[2] / "runtime/openclaw/record.py",
)
record = importlib.util.module_from_spec(spec)
spec.loader.exec_module(record)


def chat():
    return {
        "model": "qwen3:4b-instruct",
        "messages": [{"role": "system", "content": "private synthetic test"},
                     {"role": "user", "content": "po_1042"}],
        "tools": [{"type": "function", "function": {"name": "evidence__" + name, "parameters": {
            "type": "object", "properties": {arg: {"type": "string"}}, "required": [arg],
        }}} for name, arg in [
            ("get_payout", "payout_id"), ("get_provider_history", "provider_payment_id"),
            ("find_webhook_receipts", "provider_payment_id"),
        ]],
    }


def test_safe_inventory():
    body = chat()
    summary = record.inventory(body)
    assert summary["tool_count"] == 3
    assert summary["initial"] and summary["phase"] == "gather"
    assert "private" not in json.dumps(summary)
    body["messages"].append({"role": "tool", "content": "pid_hidden"})
    assert not record.inventory(body)["initial"]
    assert "pid_hidden" not in str(record.inventory(body))
    body.pop("tools")
    body["messages"] = [{"role": "user", "content": "turn_token"}]
    summary = record.inventory(body)
    assert summary["tool_count"] == 0 and summary["phase"] == "explain"


@pytest.mark.parametrize("change", [
    lambda b: b.update(model="qwen3:4b-instruct-cloud"),
    lambda b: b["tools"].pop(),
    lambda b: b["tools"].append(b["tools"][0]),
    lambda b: b["tools"][0]["function"]["parameters"]["properties"].update(path={}),
    lambda b: b["messages"][0].update(content="Working directory: /sandbox/private/run"),
    lambda b: b["messages"][1].update(content="pid_hidden"),
    lambda b: b["messages"][1].update(content="case A P3 WQ1"),
])
def test_reject_unexpected_inventory_and_preload(change):
    body = chat()
    change(body)
    with pytest.raises(ValueError):
        record.inventory(body)


@pytest.mark.parametrize(("header", "allowed"), [
    (None, True), ("Bearer ollama-local", True), ("Bearer unsafe", False), ("Basic unsafe", False),
])
def test_only_synthetic_marker_allowed(header, allowed):
    assert record.allowed_header(header) is allowed


def test_inventory_log_visible_before_teardown(tmp_path):
    path = tmp_path / "log"
    record.log_inventory(chat(), path)
    record.log_inventory(chat(), path)
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(events) == 2 and events[0]["prompt_sha256"] == events[1]["prompt_sha256"]
    assert "private synthetic" not in path.read_text()


def test_initial_digest_and_payout_come_from_the_actual_request():
    body = chat()
    result = record.inventory(body)
    assert result["payout_id"] == "po_1042" and result["initial_leaks"] == []
    body["tools"][0]["function"]["description"] = "New description"
    second = record.inventory(body)
    assert second["prompt_sha256"] != result["prompt_sha256"]
    body["messages"][1]["content"] = "po_2043"
    assert record.inventory(body)["payout_id"] == "po_2043"


@pytest.mark.parametrize("value", ["pid_new", "scenario F", "P3", "/private/trace.json", "paid"])
def test_detect_initial_schema_leaks(value):
    body = chat()
    body["tools"][0]["function"]["parameters"]["properties"]["payout_id"]["default"] = value
    with pytest.raises(ValueError):
        record.inventory(body)


@pytest.mark.parametrize("text", ["", "po_1042 po_other", "no payout"])
def test_unverifiable_initial_id_rejected(text):
    body = chat()
    body["messages"][1]["content"] = text
    with pytest.raises(ValueError):
        record.inventory(body)


def test_static_plan_vocabulary_only_during_explanation():
    body = chat()
    assert record.model_request(body) == body
    body.pop("tools")
    body["messages"][1]["content"] = "turn_token"
    payload = record.model_request(body)
    assert "format" not in body
    shape = payload["format"]
    assert set(shape["required"]) == {"turn_token", "emphasis", "hypothesis", "links"}
    assert not shape["additionalProperties"]
    assert "const" not in str(shape)
    assert set(shape["properties"]["hypothesis"]["enum"]) == {
        "none", "missed_update_possible", "processing_delay_possible",
    }
    assert set(shape["properties"]["emphasis"]["items"]["enum"]) == {
        "internal_status", "provider_outcome", "status_mismatch", "return_receipt",
        "beneficiary_credit", "merchant_recredit",
    }
    body["messages"][1]["content"] = "other turn_token"
    assert record.model_request(body)["format"] == shape
    assert "verify_return" not in str(shape) and "P3" not in str(shape)
    assert len(record.inventory(payload)["request_sha256"]) == 64


@pytest.mark.parametrize(("mutate", "expected"), [
    (lambda b: b.pop("tools"), "missing_tools"),
    (lambda b: b["tools"].pop(), "tool_names"),
    (lambda b: b["messages"][0].update(content="/sandbox/hidden"), "private_path"),
    (lambda b: b["messages"][0].update(content="pid_hidden"), "preload"),
    (lambda b: b["messages"][1].update(content="hidden"), "payout_id"),
    (lambda b: b["tools"][0]["function"]["parameters"].update(required=[]), "tool_args"),
])
def test_categorical_reason_only(mutate, expected):
    body = chat()
    mutate(body)
    with pytest.raises(ValueError) as problem:
        record.inventory(body)
    assert str(problem.value) == expected


def test_multiple_user_messages_scan_and_hash_all_parts():
    body = chat()
    body["messages"].append({"role": "user", "content": "Read only."})
    event = record.inventory(body)
    assert event["payout_id"] == "po_1042" and event["initial_leaks"] == []
    body["messages"][-1]["content"] = "Extra instruction"
    assert record.inventory(body)["prompt_sha256"] != event["prompt_sha256"]
    assert record.inventory(body)["analyst_sha256"] == event["analyst_sha256"]
    for value in ("po_1042", "pid_hidden", "/private/run", "WQ1"):
        body["messages"][-1]["content"] = value
        with pytest.raises(ValueError):
            record.inventory(body)


def test_utc_envelope_preserves_the_full_request_and_binds_the_analyst_input():
    import hashlib

    body = chat()
    body["messages"][1]["content"] = '[Thu 2026-12-17 01:42 UTC] Call get_payout once with payout_id="po_1042". Wait for its result. If exactly one record identifies a provider_payment_id, copy that exact value to get_provider_history and find_webhook_receipts. Call each once, in order, even if history is unavailable. Otherwise stop after get_payout. Never guess or retry. After the reads reply only DONE.'
    body["messages"].insert(1, {"role": "user", "content": "Current date: 2026-12-17"})
    first = record.inventory(body)
    assert first["analyst_sha256"] == "a3a81a6dcd209815a803aa3bc40d193cbfdd6610a81c9ed424f553694e6196bc"
    assert first["request_sha256"] == hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    body["messages"][-1]["content"] = body["messages"][-1]["content"].replace("01:42", "01:43")
    second = record.inventory(body)
    assert second["request_sha256"] != first["request_sha256"]
    assert second["analyst_sha256"] == first["analyst_sha256"]
    assert second["schemas_sha256"] == first["schemas_sha256"]
    body["tools"][0]["function"]["description"] = "Read one identifier"
    assert record.inventory(body)["schemas_sha256"] != second["schemas_sha256"]
    body["messages"][-1]["content"] = body["messages"][-1]["content"].replace("UTC", "OTHER")
    assert record.inventory(body)["analyst_sha256"] != second["analyst_sha256"]


def test_all_request_schemas_hashed_even_when_empty():
    import hashlib
    body = chat()
    initial = record.inventory(body)
    body["messages"].append({"role": "tool", "content": "pid_hidden"})
    assert record.inventory(body)["schemas_sha256"] == initial["schemas_sha256"]
    body.pop("tools")
    body["messages"] = [{"role": "user", "content": "turn_token"}]
    assert record.inventory(body)["schemas_sha256"] == hashlib.sha256(b"[]").hexdigest()


@pytest.mark.parametrize(("links", "stage"), [
    ([["read", "finding", ["ref"]]], "matched_refs"),
    ([["read", "finding", []]], "refs_length"),
    ([["read", "finding", ["other"]]], "refs_content"),
    ([["read", "other", []]], "finding_name"),
    ([], "check_count"),
    ([["other", "finding", []]], "check_name"),
    ([["other"]], "link_shape"),
])
def test_explanation_diagnostics_without_revealing_content(links, stage):
    data = {"turn_token": "sensitive", "checks": ["read"],
            "findings": {"finding": {"refs": ["ref"]}}}
    body = {"messages": [{"role": "user", "content": "task\n" + json.dumps(data)}]}
    response = b"\n".join(json.dumps({"message": {"content": part}}).encode()
                          for part in ('{"links":', json.dumps(links), "}"))
    assert record.explanation_stage(body, response) == stage
    assert record.explanation_stage(body, b"sensitive") == "plan_format"


def test_binding_only_the_correlation_field_never_a_plan_choice():
    def format_for(token):
        data = {"turn_token": token, "checks": ["read"], "findings": {}}
        body = {"messages": [{"role": "user", "content": "task\n" + json.dumps(data)}]}
        return record.model_request(body)["format"]["properties"]

    one, two = format_for("a" * 32), format_for("b" * 32)
    assert one.pop("turn_token") == {"type": "string", "enum": ["a" * 32]}
    assert two.pop("turn_token") == {"type": "string", "enum": ["b" * 32]}
    assert one == two
    assert "read" not in str(one)


@pytest.mark.parametrize("allowed", [
    ["none"], ["none", "missed_update_possible"], ["none", "processing_delay_possible"],
])
def test_hypothesis_projection_limits_only_the_choice_set(allowed):
    data = {"turn_token": "c" * 32, "allowed_hypotheses": allowed}
    body = {"messages": [{"role": "user", "content": "task\n" + json.dumps(data)}]}
    fields = record.model_request(body)["format"]["properties"]
    assert fields["hypothesis"]["enum"] == allowed
    assert "enum" not in fields["links"] and "enum" not in fields["emphasis"]


def test_link_is_a_positional_triple_with_array_refs():
    body = {"messages": [{"role": "user", "content": "turn_token"}]}
    link = record.model_request(body)["format"]["properties"]["links"]["items"]
    assert link["minItems"] == link["maxItems"] == 3
    assert link["prefixItems"] == [
        {"type": "string"}, {"type": "string"},
        {"type": "array", "items": {"type": "string"}},
    ]
