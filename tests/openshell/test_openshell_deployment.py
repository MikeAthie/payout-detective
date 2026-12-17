import copy
import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OS = ROOT / "openshell"


def get(name):
    return runpy.run_path(str(OS / "qualify.py"))[name]


def normal():
    return json.loads((OS / "policy.yaml").read_text())


def test_strict_sources_and_local_only():
    p = normal()
    assert p["landlock"] == {"compatibility": "hard_requirement"}
    assert p["process"] == {"run_as_user": "sandbox", "run_as_group": "sandbox"}
    fs = p["filesystem_policy"]
    assert not fs["include_workdir"]
    assert fs["read_write"] == ["/sandbox", "/dev/null"]
    assert set(fs["read_only"]) == {
        "/lib", "/var/log", "/tmp", "/usr", "/etc", "/app", "/proc", "/dev/urandom",
        "/evidence/internal", "/evidence/provider", "/evidence/ingress",
    }
    assert list(p["network_policies"]) == ["local_ollama"]
    rule = p["network_policies"]["local_ollama"]
    assert rule["binaries"] == [{"path": "/usr/local/bin/node"}]
    assert rule["endpoints"] == [{
        "host": "host.openshell.internal", "port": 11434,
        "protocol": "rest", "enforcement": "enforce",
        "rules": [{"allow": {"method": "POST", "path": "/api/chat"}},
                  {"allow": {"method": "GET", "path": "/api/tags"}},
                  {"allow": {"method": "POST", "path": "/api/show"}}],
    }]


def test_only_difference_is_one_grant():
    expected = normal()
    expected["filesystem_policy"]["read_only"].remove("/evidence/provider")
    assert get("policy")(True) == expected
    assert get("policy")(False) == normal()


@pytest.mark.parametrize("path", ["/", "/evidence", "/evidence/provider", "/home"])
@pytest.mark.parametrize("key", ["read_only", "read_write"])
def test_reject_broader_effective_grants(path, key):
    p = get("policy")(True)
    bad = copy.deepcopy(p)
    bad["filesystem_policy"][key].append(path)
    with pytest.raises(ValueError):
        get("check_effective")(bad, p)


def test_workload_startup_required():
    logs = """OCSF CONFIG:ENABLED [INFO] Landlock filesystem sandbox available [abi:v5 compat:HardRequirement ro:11 rw:2]
OCSF CONFIG:ENABLED [INFO] Applying Landlock filesystem sandbox [abi:V5 compat:HardRequirement ro:14 rw:2]
OCSF CONFIG:ENABLED [INFO] Landlock ruleset built [rules_applied:16 skipped:0]"""
    check = get("check_logs")
    assert check(logs, normal()) == {"abi": 5, "applied": 16, "skipped": 0}
    for bad in ["", "startup failed", logs.replace("HardRequirement", "BestEffort"),
                logs.replace("16", "9"), logs.replace("ro:11", "ro:8"),
                logs.replace("skipped:0", "skipped:1"), logs.replace("5", "1"),
                logs + "\nSkipping inaccessible Landlock path"]:
        with pytest.raises(ValueError):
            check(bad, normal())


def test_no_private_context_or_extra_data():
    rules = (ROOT / ".dockerignore").read_text().splitlines()
    assert rules[0] == "**"
    assert set(rules[1:]) == {
        "!pyproject.toml", "!uv.lock", "!src/payout_detective/**/*.py",
        "!runtime/openclaw/prompt/index.mjs", "!runtime/openclaw/prompt/openclaw.plugin.json",
        "!openshell/workload.py", "!openshell/reader_guard.py",
        *{f"!fixtures/{src}/{case}.json" for src in ("internal", "provider", "ingress") for case in "ABF"},
    }
    image = (OS / "Dockerfile").read_text()
    assert "COPY . " not in image and "USER sandbox" in image
    assert "uv sync --locked --no-dev --no-editable" in image
    assert "WORKDIR /sandbox" in image
    assert "runtime/openclaw/prompt/ /app/runtime/openclaw/prompt/" in image
    for src in ("internal", "provider", "ingress"):
        assert f"fixtures/{src}/ /evidence/{src}/" in image
    for line in image.splitlines():
        if line.startswith("FROM ") and ":" in line:
            assert "@sha256:" in line


def test_openclaw_finishes_its_install_before_read_only_launch():
    docker = (OS / "Dockerfile").read_text()
    assert "RUN openclaw --version" in docker
    assert docker.index("RUN openclaw --version") < docker.index("FROM probe AS workload")
