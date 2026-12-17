"""Check internal agreement of sealed observations without accessing the answer key."""

from datetime import datetime
from itertools import pairwise

_LOOKUP, _HISTORY, _INGRESS = "get_payout", "get_provider_history", "find_webhook_receipts"
_SOURCES = {
    _LOOKUP: ("internal", "updated_at"),
    _HISTORY: ("provider", "occurred_at"),
    _INGRESS: ("ingress", "received_at"),
}
_MISSING = object()


def _one(rows, name):
    matches = [r for r in rows or [] if r.get("tool") == name]
    return matches[0] if len(matches) == 1 else {}


def _before(value, cutoff):
    if _MISSING in (value, cutoff):
        return _MISSING
    try:
        at, limit = map(datetime.fromisoformat, (value, cutoff))
        return at.tzinfo is not None and limit.tzinfo is not None and at <= limit
    except (TypeError, ValueError):
        return False


def _handler_checks(check, tool, event, refs, cutoff):
    coverage = event.get("coverage") or {}
    outcome = event.get("outcome", _MISSING)
    # U1 is reserved for an explicit provider outage. Unknown coverage alone
    # does not imply an outage, and successful reads may have no records.
    if tool == _HISTORY and refs and refs[0] == "U1":
        check("outcome", "unavailable", outcome)
        check("outage.coverage", "unknown", coverage.get("kind", _MISSING))
        check("outage.records", [], event.get("observations", _MISSING))
        return
    if event.get("observations"):
        check("outcome", "ok", outcome)
    if tool == _LOOKUP:
        check("point_cutoff", cutoff, coverage.get("as_of", _MISSING))
    elif "kind" not in coverage:
        check("coverage.captured", True, _MISSING)
    elif coverage["kind"] == "interval":
        query = coverage.get("requested") or []
        check("requested_cutoff", cutoff, query[1] if len(query) == 2 else _MISSING)


def _wire_checks(check, wire, source, field, event, summary, timeline, statuses, cutoff):
    check("wire.source", source, wire.get("source", _MISSING))
    check("wire.cutoff", cutoff, wire.get("as_of", _MISSING))
    for key in ("coverage", "outcome"):
        check("wire." + key, wire.get(key, _MISSING), event.get(key, _MISSING))
    records, refs = wire.get("records"), summary.get("refs")
    check("wire.query_ref", wire.get("query_ref", _MISSING), refs[0] if refs else _MISSING)
    if records is None:
        check("wire.records", True, _MISSING)
        return
    check(
        "wire.refs",
        sorted((r.get("ref") for r in records), key=str),
        sorted(refs[1:], key=str) if refs else _MISSING,
    )
    seen = event.get("observations")
    check("wire.count", len(records), len(seen) if seen is not None else _MISSING)
    for i, row in enumerate(records):
        prefix = f"wire.record.{i}."
        observation = seen[i] if seen and i < len(seen) else {}
        for key in ("observed_at", field):
            check(prefix + key, row.get(key, _MISSING), observation.get(key, _MISSING))
        if timeline is None:
            continue
        positions = [j for j, point in enumerate(timeline) if point.get("ref") == row.get("ref")]
        check(prefix + "occurrences", 1, len(positions))
        if len(positions) != 1:
            continue
        (j,) = positions
        check(prefix + "time", row.get(field, _MISSING), timeline[j].get("at", _MISSING))
        status = statuses[j] if statuses and j < len(statuses) else {}
        check(prefix + "status", row.get("status", _MISSING), status.get("status", _MISSING))
        # Internal records have no statusDetails field.
        if source != "internal":
            check(
                prefix + "detail",
                row.get("statusDetails", _MISSING),
                status.get("statusDetails", _MISSING),
            )


def project_consistency(record):
    """Caller supplies a classified, keyed case. An omitted comparison side stays unverified."""
    want, got = {}, {}
    case, mode = record.get("case"), record.get("mode")
    if case not in {*"ABCDEFG", "H1", "H2"} or mode not in ("live", "offline"):
        return want, got
    offline, interrupted = mode == "offline", case == "H1"
    obs = record.get("observation") or {}
    result = obs.get("result") or {}
    events, summaries = result.get("handler_events"), result.get("safe_call_summary")
    calls, wire = obs.get("calls"), obs.get("wire")
    assessment = result.get("assessment") or {}
    timeline, statuses = assessment.get("timeline"), assessment.get("timeline_status")
    cutoff = result.get("as_of", _MISSING)

    def emit(name, expected, actual):
        key = "consistency." + name
        if expected is not _MISSING:
            want[key] = expected
        if actual is not _MISSING:
            got[key] = actual
        elif expected is _MISSING:
            # Neither side was logged. Retain an explicit missing-proof check.
            want[key + ".captured"] = True

    tools = [_LOOKUP, _HISTORY] if interrupted else list(_SOURCES)
    layers = {"handlers": events, "summary": summaries}
    if offline:
        layers["calls"] = calls
        emit(
            "wire.tools",
            sorted([_LOOKUP] if interrupted else tools),
            sorted(wire) if wire is not None else _MISSING,
        )
    order = [e.get("tool") for e in events] if events is not None else _MISSING
    for layer, rows in layers.items():
        names = [r.get("tool") for r in rows] if rows is not None else _MISSING
        emit(
            layer + ".tools",
            sorted(tools),
            sorted(names, key=str) if rows is not None else _MISSING,
        )
        if layer != "handlers":
            emit(layer + ".order", order, names)
    if events:
        emit("lookup_first", _LOOKUP, order[0])
    if interrupted:
        emit("interrupted.assessment", None, result.get("assessment", _MISSING))
    else:
        for i, (previous, current) in enumerate(pairwise(timeline or [])):
            emit(
                f"timeline.chronology.{i}",
                True,
                _before(previous.get("at", _MISSING), current.get("at", _MISSING)),
            )
        emit(
            "timeline.sources",
            True,
            all(t.get("source") in {s for s, _ in _SOURCES.values()} for t in timeline)
            if timeline is not None
            else _MISSING,
        )
        emit(
            "timeline.status_count",
            len(timeline) if timeline is not None else _MISSING,
            len(statuses) if statuses is not None else _MISSING,
        )
    for tool in tools:

        def check(name, expected, actual, prefix=tool):
            emit(prefix + "." + name, expected, actual)

        event, summary, call = _one(events, tool), _one(summaries, tool), _one(calls, tool)
        pending = interrupted and tool == _HISTORY
        if events and tool in order:
            check("sequence", order.index(tool) + 1, event.get("sequence", _MISSING))
        check("status", "pending" if pending else "ok", event.get("status", _MISSING))
        check("summary.error", "pending" if pending else None, summary.get("error_code", _MISSING))
        if offline:
            check("committed", not pending, call.get("committed", _MISSING))
        if pending:
            for key in ("outcome", "coverage", "retrieved_at"):
                check(key, None, event.get(key, _MISSING))
            check("observations", [], event.get("observations", _MISSING))
            check("refs", [], summary.get("refs", _MISSING))
            continue

        source, field = _SOURCES[tool]
        seen, refs = event.get("observations"), summary.get("refs")
        _handler_checks(check, tool, event, refs, cutoff)
        check(
            "record_count",
            len(refs) - 1 if refs is not None else _MISSING,
            len(seen) if seen is not None else _MISSING,
        )
        for i, point in enumerate(seen or []):
            for key in (field, "observed_at"):
                check(f"cutoff.{i}.{key}", True, _before(point.get(key, _MISSING), cutoff))
        if tool == _INGRESS:
            check(
                "coverage",
                event.get("coverage", _MISSING),
                assessment.get("ingress_coverage", _MISSING),
            )
        if not interrupted:
            points = [p for p in timeline or [] if p.get("source") == source]
            check(
                "timeline.refs",
                sorted(refs[1:], key=str) if refs else _MISSING,
                sorted((p.get("ref") for p in points), key=str)
                if timeline is not None
                else _MISSING,
            )
            # Live handlers expose observation times but no per-record refs or statuses.
            times = sorted((p.get(field) for p in seen), key=str) if seen is not None else _MISSING
            check(
                "timeline.times",
                times,
                sorted((p.get("at") for p in points), key=str)
                if timeline is not None
                else _MISSING,
            )
        if offline:
            check("text_matches", True, call.get("text_matches", _MISSING))
            check("is_error", False, call.get("is_error", _MISSING))
            _wire_checks(
                check,
                (wire or {}).get(tool) or {},
                source,
                field,
                event,
                summary,
                timeline,
                statuses,
                cutoff,
            )
    return want, got
