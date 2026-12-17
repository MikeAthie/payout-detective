"""Run the offline QA matrix with scripted turns and real evidence readers."""
import argparse
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from . import campaign as c
from .runner import run_case


def cases(name, tmp_path, fixtures):
    fault = {"omit-provider": "get_provider_history", "omit-ingress": "find_webhook_receipts",
             "commit-delay": "commit-delay", "commit-failure": "commit-failure"}.get(name)
    case = name if name in [*"ABCDEF", "H1", "H2"] else "A"
    return run_case(case, tmp_path, fixtures=fixtures, fault=fault, reverse=name == "reverse-A")


def add_package(jobs, entries, capture, group):
    for slug, ids in entries.items():
        if slug in jobs or not ids or not set(ids) <= c.coverage().keys():
            raise ValueError(f"duplicate or invalid subcase {slug}")
        jobs[slug] = (group or slug, ids, capture)


def matrix():
    jobs = {}
    common = ["S01-05", "S03-01", "S07-01"]
    add_package(jobs, {
        "A": common + ["S01-01","S08-02","S10-01","S07-04"],
        "B": common + ["S01-01","S04-03","S05-01","S06-03","S08-03","S10-02"],
        "C": common + ["S06-04","S07-02","S08-03"],
        "D": common + ["S05-02","S07-04","S08-02","S10-03"],
        "E": common + ["S05-03","S07-04","S08-02","S10-03"],
        "F": ["S01-05","S02-02","S03-02"],
        "H1": ["S01-03","S06-03","S10-04","S10-05"],
        "H2": ["S01-03","S02-03","S10-04","S10-05"],
    }, cases, None)
    add_package(jobs, {
        "reverse-A": ["S06-01", "S07-01"],
        "commit-delay": ["S03-02"], "commit-failure": ["S03-02"],
        "omit-provider": ["S06-03", "S08-01"],
        "omit-ingress": ["S06-03", "S08-01"],
    }, cases, "A")
    return jobs


def suite():
    jobs = matrix()
    for module, case in (("admission_cases", None), ("time_cases", None),
                         ("receipt_cases", None), ("explanation_cases", "G"),
                         ("failure_cases", None)):
        package = import_module(f"tests.qa.{module}")
        add_package(jobs, package.CASES, package.capture, case)
    missing = set(c.coverage()) - {i for _, ids, _ in jobs.values() for i in ids}
    if missing - set(c.OWNERS["P09"].split()) - {"S02-01"}:
        raise ValueError(f"missing offline assignments {missing}")
    return jobs


def execute(root, jobs, fixtures, retries=()):
    for name, (case, ids, capture) in jobs.items():
        previous = sorted((root / "attempts").glob(name + ".*.json"))
        if previous and name not in retries:
            if c.read(previous[-1])["observation"].get("cleanup") is False:
                raise RuntimeError("prior cleanup unconfirmed")
            continue
        uid = c.begin(root, name, case, "offline", ids,
                      command=f"{capture.__module__}.{capture.__name__}({name})",
                      retry=previous[-1].stem if previous else None)
        started = monotonic()
        try:
            with TemporaryDirectory(prefix="pd-offline-") as tmp:
                workspace = Path(tmp) / "run"
                workspace.mkdir()
                row = capture(name, workspace, fixtures)
            row["elapsed_seconds"] = round(monotonic() - started, 4)
            c.end(root, uid, row, 'BLOCKED' if row.get('blocked_reason') else 'CAPTURED')
        except Exception as exc:
            c.end(root, uid, {"failure": type(exc).__name__,
                              "elapsed_seconds": round(monotonic()-started, 4)}, "BLOCKED")
            print(uid, "blocked", type(exc).__name__, flush=True)
            continue
        print(uid, "captured", flush=True)
        if (row.get("cleanup") is False or row.get("child_stopped") is False
                or row.get("write_attempt") or row.get("private_leak") or
                row.get("hashes_before") != row.get("hashes_after")):
            raise RuntimeError(f"review isolation or cleanup at {uid}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--retry", action="append", default=[])
    args = parser.parse_args()
    root, fixtures = args.base / "offline", (args.base / "fixtures").resolve()
    jobs = suite()
    build = dict(candidate=args.revision, fixtures=c.hashes(fixtures),
                 analyst="po_1042", agent="scripted", transport="stdio")
    if not root.exists():
        c.prepare(root, build, jobs.keys())
    if c.read(root / "plan.json")["build"] != build:
        raise ValueError("changed inputs")
    execute(root, jobs, fixtures, args.retry)
    c.reconcile(root)


if __name__ == "__main__":
    main()
