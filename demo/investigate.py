"""Run a synthetic case through the CLI, MCP readers and Python decision logic."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.integration.offline import run_case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=tuple("ABCDEF"), nargs="?", default="A")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Use normal Python mode so the evidence checks run.")
    with TemporaryDirectory() as tmp:
        notes = []
        run_case(args.case, Path(tmp), on_validated=notes.append)
        note, = notes
    print("Offline simulation | scripted agent turns | real synthetic readers | no OpenShell")
    print()
    print("\n".join(line for line in note.splitlines() if not line.startswith("Run ")))


if __name__ == "__main__":
    main()
