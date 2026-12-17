"""Per-investigation storage. Only the two empty turn directories are agent workspaces."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory


@dataclass(frozen=True)
class RunWorkspace:
    root: Path
    gather: Path
    explain: Path
    private: Path
    trace: Path
    manifest: Path


@contextmanager
def run_workspace() -> Iterator[RunWorkspace]:
    # Use the configured sandbox directory explicitly. Never fall back on a
    # different writable location if the configured directory is inaccessible.
    with TemporaryDirectory(prefix="pd-", dir=os.environ.get("TMPDIR")) as directory:
        root = Path(directory)
        private = root / "private"
        workspace = RunWorkspace(
            root,
            root / "gather",
            root / "explain",
            private,
            private / "trace",
            private / "manifest.json",
        )
        for path in (private, workspace.trace, workspace.gather, workspace.explain):
            path.mkdir(mode=0o700)
        yield workspace
