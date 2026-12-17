"""S10-05. Exercise private filesystem setup independently of the runner."""

import os
import stat

import pytest

from payout_detective.workspace import run_workspace


@pytest.mark.parametrize("interrupt", [False, True])
def test_empty_isolated_workspaces_are_always_removed(tmp_path, monkeypatch, interrupt):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    with run_workspace() as first:
        try:
            with run_workspace() as second:
                assert first.root != second.root
                assert second.root.is_absolute() and second.root.parent == tmp_path
                assert second.gather != second.explain
                for path in (second.gather, second.explain, second.trace):
                    assert path.is_dir() and not list(path.iterdir())
                    assert path.is_relative_to(second.root)
                assert second.trace.is_relative_to(second.private)
                assert second.private.parent == second.gather.parent == second.explain.parent
                assert not second.manifest.exists()
                assert second.manifest.parent == second.private
                if os.name == "posix":
                    for path in (
                        second.root,
                        second.private,
                        second.trace,
                        second.gather,
                        second.explain,
                    ):
                        assert stat.S_IMODE(path.stat().st_mode) == 0o700
                second.manifest.write_text("sensitive")
                (second.trace / "1").write_text("sensitive")
                if interrupt:
                    raise KeyboardInterrupt
        except KeyboardInterrupt:
            assert interrupt
        assert not second.root.exists()
        assert first.root.exists()
    assert not list(tmp_path.iterdir())


def test_private_directory_creation_failure_removes_partial_setup(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    from pathlib import Path

    mkdir = Path.mkdir

    def fail_trace(self, *args, **kwargs):
        if self.name == "trace":
            raise PermissionError("private path")
        mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", fail_trace)
    with pytest.raises(PermissionError), run_workspace():
        pytest.fail("incomplete workspace yielded")
    assert not list(tmp_path.iterdir())
