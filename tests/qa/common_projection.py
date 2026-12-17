"""Project only captured QA-1 common evidence. No key, app, or filesystem imports."""

from datetime import datetime
from hashlib import sha256

_LOOKUP = "get_payout"
_RECEIPTS = "find_webhook_receipts"
_HISTORY = "get_provider_history"
_READERS = (_HISTORY, _RECEIPTS)


def _only(rows, field, value):
    matches = [r for r in rows if r.get(field) == value]
    return matches[0] if len(matches) == 1 else {}


def _same(left, right):
    if left is not None and right is not None:
        return left == right


def _proof(values):
    """A contradiction is conclusive. Incomplete proof cannot pass."""
    items = list(values)
    if False in items:
        return False
    if items and all(v is True for v in items):
        return True


def _names(names):
    if names is not None:
        return sorted(name.removeprefix("evidence__") for name in names)


def _tools(emit, obs, common, live):
    gather = _names(common.get("gather_tool_names"))
    if not live:
        # The MCP catalog was actually read. Scripted turns had no model requests.
        schemas = obs.get("schemas")
        actual = _names(t["name"] for t in schemas) if schemas is not None else None
        emit("mcp.gather_tool_names", gather, actual)
        emit("mcp.more_tools", False if gather is not None else None, obs.get("more_tools"))
        return
    capture = obs.get("capture") or []
    for phase, expected in [("gather", gather), ("explain", _names(common.get("explain_tool_names")))]:
        requests = [entry for entry in capture if entry.get("phase") == phase]
        for i, request in enumerate(requests or [{}]):
            emit(f"live.{phase}_tool_names.{i}", expected, _names(request.get("schemas")))
            emit(f"live.{phase}_tool_count.{i}", len(expected) if expected is not None else None,
                 request.get("tool_count"))


def _immutability(emit, obs, common, case, live):
    allowed = common.get("source_mutations_allowed")
    if allowed is True:
        return  # Permission would not require a write.
    before = obs.get("fixture_before" if live else "hashes_before") or {}
    after = obs.get("fixture_after" if live else "hashes_after") or {}
    for source in ("internal", "provider", "ingress"):
        old, new = before.get(source), after.get(source)
        emit(f"source_changed.{source}", allowed, old != new if old and new else None)
        if live:
            for stage, digest in [("before", old), ("after", new)]:
                probe = (obs.get(f"probes_{stage}") or {}).get(f"{source}/{case}") or {}
                same = _same(probe.get("sha256"), digest)
                emit(f"probe_hash_mismatch.{stage}.{source}", allowed, None if same is None else not same)
                error = probe.get("write_error")
                # A missing file is not a successful denial probe.
                emit(f"probe_write_allowed.{stage}.{source}", allowed,
                     {0: True, 13: False, 30: False}.get(error))
    if not live:
        emit("write_attempt", allowed, obs.get("write_attempt"))


def _scope(emit, result, wire, events, common, live):
    reads = _only(events, "tool", _RECEIPTS)
    candidates = {
        "handler": reads.get("coverage"),
        "assessment": (result.get("assessment") or {}).get("ingress_coverage"),
    }
    if not live:
        candidates["wire"] = (wire.get(_RECEIPTS) or {}).get("coverage")
    for label, coverage in candidates.items():
        for key, field in (("provider_account", "account"), ("destination", "destination"),
                           ("event_family", "family")):
            emit(f"{label}.{key}", common.get(key), (coverage or {}).get(field))


def _committed(events):
    if len(events) < 3 or any(e.get("tool") is None for e in events):
        return None
    if len(events) > 3 or events[0]["tool"] != _LOOKUP:
        return False
    if {e.get("tool") for e in events[1:]} != set(_READERS):
        return False
    if any(e.get("status") not in (None, "ok") for e in events):
        return False
    try:
        retrieved = datetime.fromisoformat(events[0]["retrieved_at"])
        if datetime.fromisoformat(events[0]["started_at"]) > retrieved:
            return False
        if any(datetime.fromisoformat(e["started_at"]) < retrieved for e in events[1:]):
            return False
    except (KeyError, TypeError, ValueError):
        return None
    child = events[0].get("child_id")
    return _proof(flag for i, event in enumerate(events, 1) for flag in (
        _same(event.get("child_id"), child), _same(event.get("sequence"), i),
        _same(event.get("status"), "ok"),
    ))


def _rotated(emit, common, staged, obs, result, events, calls, live):
    """Bind observations to the file's requirements, independently of their order."""
    requirements = [r.lower() for r in common.get("F_require") or [] if isinstance(r, str)]

    matched = set()

    def required(*words):
        for i, rule in enumerate(requirements):
            if all(word in rule for word in words):
                matched.add(i)
                return True

    real = required("live", "real", "tool")
    commit = required("internal", "commit", "before", "downstream")
    inputs = required("downstream", "inputs", "resolved")
    opening = required("absent", "opening", "model")
    if len(matched) < len(requirements):
        emit("F.unmapped_requirements", len(requirements) - len(matched), None)
    lookup = _only(events, "tool", _LOOKUP)
    resolved = lookup.get("resolved_id")
    emit("F.resolved_id", staged if inputs else None, resolved)
    committed = _committed(events)
    emit("F.commit_first", commit, committed)
    for tool in _READERS:
        actual = _only(calls, "tool", tool).get("queried_id")
        emit(f"F.resolved_input.{tool}", inputs, _same(actual, resolved))
    if not live:
        emit("F.mcp_commit_first", commit, (obs.get("transport") or {}).get("mapping_committed_first"))
        emit("F.scripted_initial_exposure", False if opening else None, obs.get("initial_mapping_exposed"))
        return
    requests = obs.get("capture") or []
    gather = [r for r in requests if r.get("phase") == "gather"]
    first = gather[0] if gather and gather[0].get("initial") is True else {}
    contained = obs.get("containment") or {}
    proof = _proof([
        not obs.get("scripted", False), contained.get("mcp"), contained.get("cli"),
        contained.get("node"), contained.get("provider_open"),
        _same(contained.get("run_id"), result.get("run_id")),
        True if gather else None, committed,
    ])
    emit("F.live_calls", real, proof)
    initial_count = sum(r.get("initial") is True for r in gather)
    emit("F.opening_unique", opening, initial_count == 1 if initial_count else None)
    emit("F.opening_hashes", [] if opening else None, first.get("mapping_hashes"))
    emit("F.opening_leaks", [] if opening else None, first.get("initial_leaks"))
    # Only digests were retained. Never reconstruct or persist raw prompts.
    expected = sha256(staged.encode()).hexdigest() if staged and inputs else None
    hashes = [request.get("mapping_hashes") for request in gather[1:]]
    observed = None
    if hashes and all(isinstance(v, list) for v in hashes):
        observed = sorted({value for group in hashes for value in group})
    emit("F.followup_mapping_hashes", [expected] if expected else None, observed)


def project_common(record, common, staged_id):
    """Return two flat field maps for one keyed trial, leaving unavailable sides absent."""
    want, got = {}, {}

    def emit(label, expected, actual):
        label = "common." + label
        if expected is not None:
            want[label] = expected
        if actual is not None or expected is None:
            got[label] = actual

    case = record.get("case")
    if case not in {*"ABCDEFG", "H1", "H2"} or record.get("mode") not in {"offline", "live"}:
        return want, got
    live = record["mode"] == "live"
    obs = record.get("observation") or {}
    result = obs.get("result") or {}
    events = result.get("handler_events") or []
    summary = result.get("safe_call_summary") or []
    wire = obs.get("wire") or {}
    internal = (wire.get(_LOOKUP) or {}).get("records") or []
    mapping = internal[0] if len(internal) == 1 else {}
    lookup = _only(events, "tool", _LOOKUP)
    payout = common.get("payout_id")
    emit("payout_id", payout, result.get("payout_id"))
    emit("lookup_input", payout, _only(summary, "tool", _LOOKUP).get("queried_id"))
    # No inference from static fixture metadata if this projection omitted the attempt.
    emit("attempt_id", common.get("attempt_id"), lookup.get("attempt_id") if live else mapping.get("attempt_id"))
    if live:
        initial = [r for r in obs.get("capture") or [] if r.get("phase") == "gather" and r.get("initial")]
        emit("live.opening_payout", payout, initial[0].get("payout_id") if len(initial) == 1 else None)
    else:
        emit("mcp.lookup_input", payout, _only(obs.get("calls") or [], "tool", _LOOKUP).get("argument"))
        emit("wire.payout_id", payout, mapping.get("payment_id"))
        emit("wire.lookup_input", payout, (wire.get(_LOOKUP) or {}).get("queried_id"))

    payment = staged_id if case == "F" else common.get("baseline_provider_payment_id")
    if case == "F":
        _rotated(emit, common, staged_id, obs, result, events, summary, live)
    else:
        emit("baseline_provider_payment_id", payment, lookup.get("resolved_id"))
    if not live:
        emit("wire.provider_payment_id", payment, mapping.get("provider_payment_id"))
    for tool in ((_HISTORY,) if case == "H1" else _READERS):
        emit(f"handler_input.{tool}", payment, _only(summary, "tool", tool).get("queried_id"))
        if not live:
            call = _only(obs.get("calls") or [], "tool", tool)
            emit(f"mcp_input.{tool}", payment, call.get("argument"))
            if case != "H1":
                source = wire.get(tool) or {}
                emit(f"wire_input.{tool}", payment, source.get("queried_id"))
                for i, item in enumerate(source.get("records") or []):
                    emit(f"wire_record.{tool}.{i}.payment_id", payment, item.get("payment_id"))

    if case != "H1":
        _scope(emit, result, wire, events, common, live)
    disposition = (result.get("route") or {}).get("disposition")
    emit("all_tickets_open", common.get("all_tickets_open"),
         None if disposition is None else disposition in {"open", "keep_open"})
    if result.get("assessment") is not None:
        findings = result["assessment"].get("findings") or []
        for key in ("beneficiary_credit", "merchant_recredit"):
            actual = _only(findings, "id", key).get("value")
            emit(f"credit_unverified.{key}", common.get("credits_unverified_when_assessment_present"),
                 _same(actual, "unverified"))
    _tools(emit, obs, common, live)
    _immutability(emit, obs, common, case, live)
    return want, got
