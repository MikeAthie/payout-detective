"""Local handoff of the blind campaign. Exclude loose logs, source and workspace data."""
import argparse
from hashlib import sha256
from pathlib import Path
from statistics import median
from zipfile import ZIP_DEFLATED, ZipFile

from . import audit, campaign as c


def pack(base, fingerprint, output):
    """Read a verified allowlist only, and recheck each input before archiving it."""
    seal = audit.validate(base, fingerprint)
    members = {"sealed.json": fingerprint, **seal["files"]}
    for name, expected in seal["streams"].items():
        members[f"{name}/manifest.json"] = expected
        manifest = c.verify(base / name, expected)
        members.update({f"{name}/{rel}": h for rel, h in manifest["files"].items()})
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as package:
        for rel, expected in sorted(members.items()):
            path = base / rel
            if not path.resolve().is_relative_to(base.resolve()) or path.is_symlink():
                raise ValueError("member outside the campaign")
            content = path.read_bytes()
            if sha256(content).hexdigest() != expected:
                raise ValueError("file changed during packaging")
            package.writestr(rel, content)
    with ZipFile(output) as package:
        if set(package.namelist()) != set(members) or package.testzip() is not None:
            raise ValueError("archive incomplete")
        for name, expected in members.items():
            if sha256(package.read(name)).hexdigest() != expected:
                raise ValueError("archived data differs")


def markdown(info, controls, fingerprint):
    off, live = info["offline"], info["live"]
    lines = ["# Payout Detective · Blind QA record", "",
             "**Business outcomes remain UNVERIFIED.** The independent answer file is still with the reviewer. "
             "This record covers execution, repeatability and sandbox controls.", "",
             f"**Campaign SHA-256**  \n`{fingerprint}`", "",
             "## Coverage", "",
             "| Mode | Scheduled | Recorded attempts |",
             "| --- | ---: | ---: |",
             f"| Offline with scripted turns | {off['planned']} | {off['attempts']} |",
             f"| Live investigations | {live['planned']} | {live['attempts']} |",
             f"| Separate control records | — | {live['controls']} |", "",
             f"The recorder observed {info['requests']} model requests. "
             f"Capture integrity is **{controls['capture_integrity']}**. "
             f"The campaign has {len(info['blocked'])} blocked or unrun attempts.", "",
             "## Live timings", "",
             "CLI times include model wait. Sandbox preparation and teardown are outside these times. "
             "The offline campaign and test suite ran concurrently for part of this series.", ""]
    for kind in ("cold","warm"):
        values = [r["seconds"] for r in info["attempts"] if r["start"]==kind and r["seconds"] is not None]
        if values:
            lines.append(f"- {kind.capitalize()} starts had a median of {median(values):.3f} seconds "
                         f"across {len(values)} observation{'s' if len(values)!=1 else ''}.")
    lines.extend(["", "| Slot | Start | Seconds | Requests | Cleanup | Flags |",
                  "| --- | --- | ---: | ---: | --- | --- |"])
    for row in info["attempts"]:
        seconds = f"{row['seconds']:.3f}" if row["seconds"] is not None else "—"
        cleanup = {True:"Confirmed",False:"Failed",None:"Unknown"}[row["cleanup"]]
        lines.append(f"| {row['id']} | {row['start'] or '—'} | {seconds} | {row['requests']} | "
                     f"{cleanup} | {', '.join(row['flags']) or '—'} |")
    lines += ["","## Consistency", "",
              "Agreement compares the structured assessment and ordered route. Two matching results "
              "can still share an error.", "", "| Comparison | Observed |","| --- | --- |"]
    results = {**controls["repeat_agreement"], "A and F":controls["rotated_agreement"],
               "A and restored A":controls["restored_A_agreement"]}
    for name, value in results.items():
        label = {True:"Identical",False:"Different",None:"Unverified"}[value]
        lines.append(f"| {name} | {label} |")
    for name, checks in controls["rotation"].items():
        label = "Confirmed" if all(checks.values()) else "See controls.json"
        lines.append(f"| {name} discovery and reuse | {label} |")
    lines.extend(["", "## OpenShell evidence", "", "| Control | Observation | Status |",
                  "| --- | --- | --- |"])
    for key, status in sorted(controls["checks"].items()):
        lines.append(f"| {key} | {c.coverage()[key]['subject']} | {status} |")
    for issue in controls["issues"]:
        lines.append(f"\n- {issue['check']} at {issue['at']} — {issue['reason']}")
    lines.extend(["", "## Next review", "",
                  "Verify the campaign digest before loading the separate answer file. Compare every "
                  "captured attempt and record any missing expectations as unverified. Preserve this "
                  "record when reporting fixes and targeted retests.", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("fingerprint")
    args = parser.parse_args()
    base, fingerprint = args.base, args.fingerprint
    index = audit.validate(base, fingerprint)
    if "coverage.json" not in index["files"]:
        raise ValueError("unverified coverage")
    data = c.read(base / "coverage.json")
    control = audit.controls(base, fingerprint)
    pack(base, fingerprint, base.with_suffix(".zip"))
    with (base / "Blind-QA.md").open("x", encoding="utf-8") as out:
        out.write(markdown(data, control, fingerprint))


if __name__ == "__main__":
    main()
