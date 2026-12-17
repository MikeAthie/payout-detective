"""OS-04 / OS-06. Independently require the same file to become unreadable."""

import errno
import runpy
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]


def proof():
    return runpy.run_path(str(ROOT / "openshell" / "qualify.py"))


def observation(error=0):
    return dict(uid=1000, gid=1000, mode=0o444, owner=0, size=321, error=error,
                sha256=None if error else "c" * 64)


def test_rejects_two_allowed_reads():
    compare = proof()["check_pair"]
    with pytest.raises(ValueError, match="EACCES"):
        compare(observation(), observation())


def test_pair():
    proof()["check_pair"](observation(), observation(errno.EACCES))


@pytest.mark.parametrize("bad", [
    {"error": errno.ENOENT}, {"error": errno.EPERM}, {"mode": 0o400}, {"uid": 0},
    {"size": 0}, {"owner": 123}, {"gid": 14}, {"sha256": "c" * 64},
])
def test_rejects_uncontrolled_failure(bad):
    compare = proof()["check_pair"]
    with pytest.raises(ValueError):
        compare(observation(), {**observation(errno.EACCES), **bad})
