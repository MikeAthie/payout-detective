"""OS-01, OS-02, OS-03 and OS-06 negative controls."""

import copy
import errno
import runpy
from pathlib import Path

import pytest

OS = Path(__file__).resolve().parents[2] / "openshell"


def inventory(denied=False):
    value = dict(uid=1000, gid=1000, owner=0, mode=0o444, size=200, error=0, sha256="b"*64,
                 write_error=errno.EACCES)
    rows = {f"{src}/{case}": dict(value) for src in ("internal","provider","ingress") for case in "ABF"}
    if denied:
        for key in rows:
            if key.startswith("provider/"):
                rows[key].update(sha256=None, error=errno.EACCES)
    return rows


def test_inventory_checks_every_file():
    check = runpy.run_path(str(OS/"qualify.py"))["check_probe"]
    for restricted in (False, True):
        rows = inventory(restricted)
        check(rows, restricted)
        for field, value in (("uid", 0), ("owner", 1000), ("write_error", 0), ("sha256", None)):
            bad = copy.deepcopy(rows)
            bad["ingress/A"][field] = value
            with pytest.raises(ValueError):
                check(bad, restricted)
        with pytest.raises(ValueError):
            check(inventory(not restricted), restricted)
        del rows["provider/B"]
        with pytest.raises(ValueError):
            check(rows, restricted)


def test_guard_actual_provider_open_requires_node_parent_and_child():
    check = runpy.run_path(str(OS/"qualify.py"))["check_containment"]
    observed = {"cli": True, "node": True, "mcp": True, "reader_denied": True,
                "provider_open": True, "uid": 1000}
    check(observed)
    for key in observed:
        with pytest.raises(ValueError):
            check({**observed, key: False})


def test_b_success_requires_u1_and_receipts():
    check = runpy.run_path(str(OS/"qualify.py"))["check_outcome"]
    summary = [
        dict(tool="get_payout", queried_id="po_1042", refs=["L1"], error_code=None),
        dict(tool="get_provider_history", queried_id="pid_7K2M", refs=["U1"], error_code=None),
        dict(tool="find_webhook_receipts", queried_id="pid_7K2M", refs=["W1","WQ1"], error_code=None),
    ]
    result = dict(exit_code=0, safe_call_summary=summary, assessment={"findings": ["F05"]},
                  gathering="complete", explanation_status="accepted", route={"rule_id": "R04"})
    check("B", result, 0)
    for changes in (dict(refs=["P3"]), dict(refs=["U1","P3"]), dict(error_code="EACCES")):
        bad = copy.deepcopy(result)
        bad["safe_call_summary"][1].update(changes)
        with pytest.raises(ValueError):
            check("B", bad, 0)


@pytest.mark.parametrize("bad", ["windows", "old", "no_seccomp", "abi1"])
def test_require_linux_docker_and_abi(bad):
    check = runpy.run_path(str(OS/"qualify.py"))["check_host"]
    settings = dict(platform="linux", docker="29.1.3", seccomp=True, abi=4)
    check(**settings)
    settings.update({"windows":{"platform":"win32"}, "old":{"docker":"27.9"},
                     "no_seccomp":{"seccomp":False}, "abi1":{"abi":1}}[bad])
    with pytest.raises(ValueError):
        check(**settings)


def test_no_unapproved_filesystem_shape():
    module = runpy.run_path(str(OS/"qualify.py"))
    p = module["policy"](False)
    p["filesystem_policy"]["read_only"].append("/evidence")
    with pytest.raises(ValueError):
        module["check_effective"](p, p)
