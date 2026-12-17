"""Produce an offline, searchable companion to the complete field comparison."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from . import audit, campaign


def project(report):
    counts = Counter()
    attempts = []
    for item in report["attempts"]:
        if not re.fullmatch(r"(?:offline|live)/attempts/[A-Za-z0-9_.-]+\.json", item["evidence"]):
            raise ValueError("unexpected evidence path")
        rows = item["rows"]
        counts.update(row["status"] for row in rows)
        attempts.append(
            dict(
                item,
                rows=[r for r in rows if r["status"] != "PASS"],
                matched=sum(r["status"] == "PASS" for r in rows),
            )
        )
    return dict(report, attempts=attempts, counts=dict(counts))


def render(folder, report, retest):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", folder):
        raise ValueError("invalid evidence folder")
    data = project(report)
    if retest is not None:
        if (
            retest["original_sha256"] != report["campaign_sha256"]
            or retest["answer_sha256"] != report["answer_sha256"]
        ):
            raise ValueError("unrelated results")
        data["regression"] = project(retest)
    payload = json.dumps(dict(data, folder=folder), ensure_ascii=True, allow_nan=False)
    if campaign.UNSAFE.search(payload):
        raise ValueError("unsafe comparison")
    template = Path(__file__).with_name("overview.html").read_text(encoding="utf-8")
    return template.replace("__DATA__", payload.replace("<", r"\u003c"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--regression", type=Path)
    args = parser.parse_args()
    if args.base.resolve().parent != args.directory.resolve().parent:
        parser.error("the grade directory must be a sibling of the evidence")
    report = campaign.read(args.directory / "comparison.json")
    audit.validate(args.base, report["campaign_sha256"])
    retest = None
    if args.regression:
        retest = campaign.read(args.directory / "regression.json")
        audit.validate(args.regression, retest["campaign_sha256"])
    html = render(args.base.name, report, retest)
    with (args.directory / "index.html").open("x", encoding="utf-8", newline="\n") as out:
        out.write(html)


if __name__ == "__main__":
    main()
