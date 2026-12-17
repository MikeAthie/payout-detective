"""Offline comparison primitives. No dependency on a particular answer file."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from .campaign import verify
from .qa_language import claims, conflicts

# Neither a missing expectation nor an explicit JSON null means "must be absent".
ABSENT = object()
_MISSING = object()


def _display(value):
    if value is ABSENT:
        return {"condition": "absent"}
    if value is _MISSING:
        return {"observed": False}
    return value


def _row(path, want, got, status, reason):
    return dict(check=path, expected=_display(want), actual=_display(got),
                status=status, reason=reason)


def verdict(rows):
    statuses = {row["status"] for row in rows}
    if "FAIL" in statuses:
        return "FAIL"
    return "PASS" if statuses == {"PASS"} else "UNVERIFIED"


def _compare(path, want, got):
    if want is ABSENT:
        passed = got is _MISSING
        yield _row(path, want, got, "PASS" if passed else "FAIL",
                   "absent" if passed else "unexpected presence")
    elif want is _MISSING or got is _MISSING:
        reason = "missing expectation" if want is _MISSING else "missing observation"
        yield _row(path, want, got, "UNVERIFIED", reason)
    elif path == "report" and isinstance(want, str) and isinstance(got, str):
        yield from compare_report(want, got)
    elif type(want) is type(got) is dict and want:
        for field in sorted(want.keys() | got.keys()):
            yield from _compare(f"{path}.{field}" if path else field,
                                want.get(field, _MISSING), got.get(field, _MISSING))
    elif type(want) is type(got) is list and (want or got):
        for i in range(max(len(want), len(got))):
            if i >= len(want):
                yield _row(f"{path}[{i}]", ABSENT, got[i], "FAIL", "additional item")
            elif i >= len(got):
                yield _row(f"{path}[{i}]", want[i], _MISSING, "FAIL", "omitted item")
            else:
                yield from _compare(f"{path}[{i}]", want[i], got[i])
    else:
        passed = type(want) is type(got) and want == got
        yield _row(path, want, got, "PASS" if passed else "FAIL",
                   "match" if passed else "different value")


def compare(expected, observed, *, required=()):
    """Compare normalized field maps. 'required' lists top-level fields to check even if both omit them."""
    rows = []
    for field in sorted(set(required) | expected.keys() | observed.keys()):
        rows.extend(_compare(field, expected.get(field, _MISSING), observed.get(field, _MISSING)))
    return rows


def grade_sealed(root, digest, adapter, *, required_for=None):
    """Map each captured record to (expected, actual), preserving all other attempts."""
    root = Path(root)
    manifest = verify(root, digest)
    scores = []
    for name in manifest["attempts"]:
        content = (root / name).read_bytes()
        if sha256(content).hexdigest() != manifest["files"][name]:
            raise ValueError("attempt changed after verification")
        record = json.loads(content)
        score = {key: record[key] for key in
                 ("id", "slot", "case", "mode", "checks", "retry", "status")}
        score.update(evidence=name, rows=[])
        if record["status"] == "CAPTURED":
            want, got = adapter(deepcopy(record))
            required = required_for(record) if required_for else ()
            score["rows"] = compare(want, got, required=required)
            score["status"] = verdict(score["rows"])
        scores.append(score)
    return scores


def compare_report(expected, observed):
    """Compare a complete expected note with a complete displayed note.

    Match exact meanings first so a citation error cannot consume a later
    correct claim. An unknown phrase never qualifies as a match or a pass.
    """
    wants = list(claims(expected))
    actual = list(claims(observed))
    rows = []
    for source, phrases in (("expected", wants), ("actual", actual)):
        for i, claim in enumerate(phrases):
            if claim.kind == "unknown":
                rows.append(_row(f"report.{source}.{claim.line}.{i+1}",
                                 claim.text if source == "expected" else _MISSING,
                                 claim.text if source == "actual" else _MISSING,
                                 "UNVERIFIED", "unrecognized wording"))
    unknown_expected = any(w.kind == "unknown" for w in wants)
    unknown_actual = any(a.kind == "unknown" for a in actual)
    needed = [w for w in wants if w.kind != "unknown"]
    remaining = [a for a in actual if a.kind != "unknown"]
    for exact in (True, False):
        missing = []
        for w in needed:
            match = next((a for a in remaining if a.kind == w.kind
                          and (a.meaning == w.meaning or not exact)), None)
            if match is None:
                missing.append(w)
                continue
            remaining.remove(match)
            rows.append(_row(f"report.{match.line}.{w.kind}", w.text, match.text,
                             "PASS" if exact else "FAIL",
                             "equivalent" if exact else "wrong evidence, order or detail"))
        needed = missing

    for w in needed:
        rows.append(_row(f"report.missing.{w.line}.{w.kind}", w.text, _MISSING,
                         "UNVERIFIED" if unknown_actual else "FAIL",
                         "unresolved claim" if unknown_actual else "missing claim"))
    for a in remaining:
        uncertain = unknown_expected and not conflicts(wants, a)
        rows.append(_row(f"report.{a.line}.{a.kind}", _MISSING, a.text,
                         "UNVERIFIED" if uncertain else "FAIL",
                         "unresolved expectation" if uncertain else "additional claim"))
    if not rows:
        rows.append(_row("report", expected, observed, "PASS", "empty report"))
    return rows
