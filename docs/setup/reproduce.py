"""Rehearse the README in a disposable directory. No live runtime is started."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
COMMANDS = (
    ("uv", "sync", "--locked", "--python", "3.12.12"),
    ("uv", "run", "--offline", "--no-sync", "python", "-m", "pytest", "-q",
     "tests/test_foundation_package.py", "tests/test_setup.py"),
    ("uv", "run", "--offline", "--no-sync", "python", "-m", "pytest", "-q", "-rs"),
)


def check(directory):
    env = os.environ.copy()
    for key in ("UV_PROJECT_ENVIRONMENT", "UV_PYTHON", "VIRTUAL_ENV", "PYTHONPATH",
                "PYTEST_ADDOPTS", "S02_OLLAMA_PROBE", "S02_OPENCLAW", "S02_NODE",
                "S02_LOCAL_PROBE"):
        env.pop(key, None)
    for command in COMMANDS:
        print("+", *command, flush=True)
        subprocess.run(command, cwd=directory, env=env, check=True)


def copy_inputs(source, destination, names):
    """Limit the uncommitted rehearsal to project files, ignoring local state."""
    for name in names:
        path = Path(name)
        if not name or path.is_absolute() or ".." in path.parts:
            continue
        if name not in {
            "pyproject.toml", "uv.lock", "README.md", ".dockerignore", ".gitignore",
            ".gitattributes", ".github/workflows/offline.yml",
            "demo/index.html", "demo/trial.html", "demo/verify.py", "demo/investigate.py",
            "demo/evidence.json", "demo/benchmark.py", "demo/benchmark.json",
            "tests/qa/overview.html", "index.html", "demo/site.css", "demo/file.svg",
            "demo/site.js", "demo/records.js", "demo/build_site.py",
            "demo/Payout-Detective.mp4", "demo/Payout-Detective.en.srt",
        }:
            if path.parts[0] not in {"docs", "src", "tests", "fixtures", "openshell", "runtime"}:
                continue
            if path.name != "Dockerfile" and path.suffix not in {
                ".py", ".json", ".yaml", ".md", ".sh", ".ps1", ".mjs",
            }:
                continue
        origin = source / path
        if origin.is_file() and origin.resolve().is_relative_to(source):
            (destination / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin, destination / path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--working-tree", action="store_true",
                        help="include uncommitted project files for development only")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="payout-check-") as temp:
        directory = Path(temp) / "project"
        directory.mkdir()
        if args.working_tree:
            print("Development snapshot, including uncommitted files", flush=True)
            files = subprocess.check_output(
                ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
            )
            copy_inputs(ROOT, directory, files.decode("utf-8").split("\0"))
        else:
            commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
            print("Committed snapshot", commit, flush=True)
            archive = Path(temp) / "project.zip"
            subprocess.run(["git", "archive", "--format=zip", "-o", archive, commit], cwd=ROOT, check=True)
            with ZipFile(archive) as snapshot:
                snapshot.extractall(directory)
        for required in ("pyproject.toml", "uv.lock", "tests/test_setup.py"):
            if not (directory / required).is_file():
                raise SystemExit(f"Missing {required} in this snapshot. Check the selected revision.")
        check(directory)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from None
