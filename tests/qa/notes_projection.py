"""Project visible claims independently. The answer supplies facts, not English strings."""
from collections import defaultdict
from datetime import datetime

from .qa_language import claims


FACTS = {
    "internal_status": {"completed": "internal-complete"},
    "provider_outcome": {"returned": "returned", "failed": "failed", "sent": "sent",
                         "unverified": "provider-unknown"},
    "status_mismatch": {"confirmed": "mismatch", "unestablished": "unproven"},
    "return_receipt": {"no_match_in_window": "missing-receipt", "unverified": "receipt-unknown",
                       "recorded": "return-receipt"},
    "beneficiary_credit": {"unverified": "beneficiary-unknown"},
    "merchant_recredit": {"unverified": "merchant-unknown"},
}
FIELDS = {word: field for field, choices in FACTS.items() for word in choices.values()}
ACTIONS = {
    "Verify the return": "verify_return", "Verify merchant re-credit": "verify_recredit",
    "Compare delivery attempts with ingress": "compare_delivery",
    "Recheck the provider": "recheck_provider", "Inspect log coverage": "inspect_coverage",
    "Inspect coverage": "inspect_coverage", "Inspect receipt log coverage": "inspect_coverage",
    "Trace processing": "trace_processing", "Trace return processing": "trace_processing",
    "Review the evidence":"review_evidence", "Perform a manual review": "manual_review",
    "Review manually":"manual_review",
}
SUPPORT = {"verify_return":"provider_outcome", "verify_recredit":"merchant_recredit",
           "compare_delivery":"return_receipt", "trace_processing":"return_receipt",
           "inspect_coverage":"return_receipt", "recheck_provider":"provider_outcome"}
HYPOTHESES = {"missed_update_possible":"hypothesis-missed",
              "processing_delay_possible":"hypothesis-delay"}


def _iso(value):
    return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M:%S UTC")


def _event(source, status):
    name = status.get("status")
    if name == "cancelled" and status.get("statusDetails") == "payment_returned":
        return {"ingress":"return-receipt", "provider":"returned"}.get(source)
    return {("internal","completed"):"internal-complete",
            ("ingress","payout_completed"):"completion-receipt",
            ("provider","payout_completed"):"sent", ("provider","failed"):"failed"}.get((source,name))


def _observed(text):
    fields = defaultdict(list)
    unknown = {}
    for claim in claims(text):
        key, value = claim.kind, claim.meaning
        if key == "unknown":
            unknown[f"note.review.{claim.line}.{len(unknown)+1}"] = claim.text
            continue
        *args, refs = value
        if key == "heading":
            # Headings do not themselves assert evidence.
            if refs:
                fields["extra"].append(claim.text)
            continue
        if key in FIELDS:
            args = [key]
            key = "finding." + FIELDS[key]
        elif key == "check":
            _, number, team, action = args
            args = [number,team,ACTIONS.get(action,action)]
        elif key == "timeline":
            key, args = "timeline", args[1:]
        elif key == "disposition":
            args[0] = {"Keep the ticket open":"open", "Close the ticket":"closed"}[args[0]]
        elif key in ("reader", "reader-error"):
            if key == "reader":
                args.append(None)
            key = "reader"
        fields[key].append([*args,list(refs)])
    return fields, unknown


ORDERED = {"timeline": ("at", "status", "refs"), "check": ("number", "team", "action", "refs")}


def _ordered(name, desired, observed, unknown, want, got):
    """Preserve every position even when only part of its expectation is known."""
    prefix = "note." + name
    uncertain = bool(unknown) and len(observed) < len(desired)
    want[prefix + ".count"] = len(desired)
    if not uncertain:
        got[prefix + ".count"] = len(observed)
    for i, values in enumerate(desired, 1):
        for field, value in zip(ORDERED[name], values, strict=True):
            if value is not None:
                want[f"{prefix}[{i}].{field}"] = value
    # When a sentence cannot be parsed, the next recognized item may have
    # shifted. Use its printed number or cited event to retain alignment.
    anchor = 0 if name == "check" else -1
    previous = 0
    for i, values in enumerate(observed, 1):
        if uncertain:
            i = next((j for j, row in enumerate(desired, 1)
                      if j > previous and row[anchor] == values[anchor]), 0)
            if not i:
                want[prefix + ".unexpected"] = []
                got.setdefault(prefix + ".unexpected", []).append(values)
                continue
            previous = i
        if i > len(desired):
            want[prefix + ".unexpected"] = []
            got.setdefault(prefix + ".unexpected", []).append(values)
            continue
        for field, value in zip(ORDERED[name], values, strict=True):
            got[f"{prefix}[{i}].{field}"] = value


def project_note(case: str, expected: dict, observation: dict):
    """Compare keyed business facts and separately named run consistency fields."""
    result = observation.get("result") or {}
    report = observation.get("report")
    if not isinstance(report, str):
        return {"note.present":True}, {}
    actual, unknown = _observed(report)
    target = defaultdict(list)
    missing = set()

    def add(key, *args, refs=()):
        target[key].append([*args,sorted(refs)])

    # Compare volatile metadata within the attempt. The key supplies dated reference
    # order, while the sealed observation supplies the corresponding clock readings.
    if all(k in result for k in ("run_id", "fixture_revision", "rules_version", "policy_version")):
        add("runtime", result["run_id"], result["fixture_revision"],
            result["rules_version"], result["policy_version"])
    else:
        missing.add("runtime")
    coverage = expected.get("coverage") or {}
    cutoff = expected.get("cutoff") or coverage.get("requested_end") or result.get("as_of")
    if result.get("payout_id") and cutoff:
        add("scope", result["payout_id"], _iso(cutoff))
    else:
        missing.add("scope")
    if "safe_call_summary" in result:
        for call in result["safe_call_summary"]:
            add("reader", call["tool"], call.get("queried_id"), call.get("error_code"),
                refs=call["refs"])
    else:
        missing.add("reader")
    if "gathering" in expected and "explanation_status" in expected:
        add("stage", expected["gathering"], expected["explanation_status"])
    else:
        missing.add("stage")

    assessment = expected.get("assessment") or {}
    findings = assessment.get("findings", {})
    accepted = expected.get("explanation_status") == "accepted"
    if "assessment" in expected and expected["assessment"] is None:
        add("incomplete")
        add("no-verdict")
    else:
        for field, mapping in FACTS.items():
            finding = findings.get(field, {})
            key = "finding." + field
            fact = mapping.get(finding.get("value"))
            if not fact or "refs" not in finding:
                missing.add(key)
                continue
            refs = finding["refs"]
            if field == "provider_outcome" and finding.get("reason_code") == "unavailable":
                add(key, fact)
                add("unavailable", refs=refs)
            elif field == "return_receipt" and fact == "return-receipt":
                add(key, fact)
                add("processing-unknown", refs=refs)
            else:
                add(key, fact, refs=refs)
        observed = result.get("assessment") or {}
        statuses = observed.get("timeline_status") or []
        events = {row["ref"]: (row, (statuses[i] or {}) if i < len(statuses) else {})
                  for i, row in enumerate(observed.get("timeline") or [])}
        if "dated_record_refs_in_order" not in assessment:
            missing.add("timeline")
        for ref in assessment.get("dated_record_refs_in_order", []):
            event, status = events.get(ref, ({},{}))
            label = _event(event.get("source"),status)
            at = _iso(event["at"]) if event.get("at") else None
            add("timeline", at, label, refs=[ref])
        query = expected.get("ingress_query_ref")
        if query and all(k in coverage for k in ("completeness","requested_start","requested_end")):
            add("coverage", coverage["completeness"], _iso(coverage["requested_start"]),
                _iso(coverage["requested_end"]), refs=[query])
            if coverage["completeness"] == "partial":
                if "covered_start" in coverage and "covered_end" in coverage:
                    add("bounds", _iso(coverage["covered_start"]), _iso(coverage["covered_end"]),
                        refs=[query])
                else:
                    missing.add("bounds")
        else:
            missing.update(("coverage", "bounds"))

    route = expected.get("route") or {}
    if "rule_id" in route and "disposition" in route:
        add("disposition", route["disposition"], route["rule_id"])
    else:
        missing.add("disposition")
    if "primary" in route and "supporting" in route:
        add("owner", route["primary"], route["supporting"])
    else:
        missing.add("owner")
    if "checks" not in route:
        missing.add("check")
    for i, check in enumerate(route.get("checks", []),1):
        action = check.get("id")
        refs = []
        if accepted:
            refs = findings.get(SUPPORT.get(action),{}).get("refs")
            if action == "verify_recredit" and refs == []:
                add("no-record")
            elif action == "verify_recredit" and refs is None:
                missing.add("no-record")
        target["check"].append([str(i), check.get("team"), action,
                                sorted(refs) if refs is not None else None])
    if accepted:
        choice = (result.get("explanation") or {}).get("hypothesis")
        if choice in HYPOTHESES and choice in expected.get("allowed_hypotheses", []):
            add(HYPOTHESES[choice])
            add("unknown-cause")
        elif choice is None or "allowed_hypotheses" not in expected:
            missing.add("hypothesis")
    add("caution")

    want, got = {}, dict(unknown)
    for name in sorted(target.keys() | actual.keys() | missing):
        desired = target.get(name, [])
        observed = actual.get(name, [])
        key = "note." + name
        if name in missing:
            got[key] = observed
            continue
        if name in ORDERED:
            _ordered(name, desired, observed, unknown, want, got)
            continue
        want[key] = desired
        # Unknown wording may replace a missing sentence. Never mask an observed
        # contradictory assertion or a recognized unsupported extra.
        if not unknown or len(observed) >= len(desired) or any(x not in desired for x in observed):
            got[key] = observed
    return want, got
