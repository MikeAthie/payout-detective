"""Host-only, append-only QA evidence. No product or answer-file imports."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets

from tests.integration.inventory import CRITERIA

OWNERS = {
    "P03": "S01-05 S02-01 S02-02 S03-01 S03-02",
    "P04": "S01-02 S03-03 S03-04 S03-05 S04-04 S05-05 S06-01 S06-02 S06-04 S08-01",
    "P05": "S04-01 S04-02 S04-05 S05-03 S07-01 S07-02 S07-03 S07-05 S08-04",
    "P06": "S04-03 S05-01 S05-02 S05-04 S07-04 S08-02 S08-03 S10-01 S10-02 S10-03",
    "P07": "S08-05 S09-01 S09-02 S09-03 S09-04",
    "P08": "S01-01 S01-03 S01-04 S02-03 S06-03 S10-04 S10-05",
    "P09": "OS-01 OS-02 OS-03 OS-04 OS-05 OS-06",
}
UNSAFE = re.compile(
    r'(?i)(?:MUTATION_SENTINEL|QA_UNSAFE_MARKER|\.handoff|[a-z]:[\\/]+Users|'
    r'/sandbox/|/tmp/|/home/|/root/|Bearer\s|"(?:turn_token|authorization|messages|api_key|private_path)"\s*:)'
)


def utc():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def coverage():
    rows = [(check, owner) for owner, group in OWNERS.items() for check in group.split()]
    if len(rows) != 52 or set(dict(rows)) != set(CRITERIA):
        raise ValueError("coverage must assign exactly one owner per acceptance ID")
    return {key: {"owner": owner, "subject": CRITERIA[key]} for key, owner in rows}


def schedule():
    return {**{f"r{r}-{case}": case for r in range(1, 4) for case in "ABCDEF"},
            "restricted-A": "denied", "restored-A": "restored"}


def hashes(root):
    return {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def stage(src, dest):
    """Only substitute the ID in F on disposable synthetic copies."""
    dest.mkdir(parents=True)
    old = json.loads((src / "internal/F.json").read_bytes())["records"][0]["provider_payment_id"]
    new = "pid_" + secrets.token_hex(16)
    if new == old or new.encode() in (src / "internal/A.json").read_bytes():
        raise ValueError("mapping collision")
    for source in ("internal", "provider", "ingress"):
        (dest / source).mkdir()
        for case in "ABCDEF":
            rel = f"{source}/{case}.json"
            data = (src / rel).read_bytes()
            if case == "F":
                if old.encode() not in data:
                    raise ValueError("unmapped F source")
                data = data.replace(old.encode(), new.encode())
            (dest / rel).write_bytes(data)
    return hashes(dest)


def save(path, data):
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)
    if UNSAFE.search(payload):
        raise ValueError("unsafe evidence")
    with path.open("x", encoding="utf-8", newline="\n") as output:
        output.write(payload + "\n")


def read(path):
    return json.loads(path.read_bytes())


def prepare(root, build, slots):
    slots = list(slots)
    if len(slots) != len(set(slots)) or not slots:
        raise ValueError("empty or duplicate slots")
    root.mkdir(parents=True)
    for folder in ("starts", "attempts"):
        (root / folder).mkdir()
    save(root / "plan.json", dict(build=build, slots=slots, criteria=coverage(), started=utc()))


def begin(root, slot, case, mode, checks, *, retry=None, **metadata):
    if (root / "manifest.json").exists():
        raise ValueError("sealed")
    if slot not in read(root / "plan.json")["slots"] or not set(checks) <= set(CRITERIA):
        raise ValueError("unknown slot or check")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", slot):
        raise ValueError("unsafe slot")
    prior = sorted((root / "starts").glob(slot + ".*.json"))
    if (prior[-1].stem if prior else None) != retry:
        raise ValueError("retry must link to the previous attempt")
    uid = f"{slot}.{len(prior)+1:03d}"
    save(root / "starts" / (uid + ".json"), dict(
        id=uid, slot=slot, case=case, mode=mode, checks=checks,
        started=utc(), retry=retry, metadata=metadata))
    return uid


def end(root, uid, observation, status="CAPTURED"):
    if (root / "manifest.json").exists() or not re.fullmatch(r"[\w.-]+\.\d{3}", uid):
        raise ValueError("sealed or invalid id")
    if status not in ("CAPTURED", "BLOCKED", "NOT RUN"):
        raise ValueError("invalid capture state")
    start = read(root / "starts" / (uid + ".json"))
    save(root / "attempts" / (uid + ".json"),
         dict(**start, status=status, finished=utc(), observation=observation))


def reconcile(root):
    plan = read(root / "plan.json")
    starts = sorted((root / "starts").glob("*.json"))
    attempts = sorted((root / "attempts").glob("*.json"))
    if [s.name for s in starts] != [a.name for a in attempts]:
        raise ValueError("incomplete attempt")
    seen = {}
    index = {k: [] for k in plan["criteria"]}
    for s, a in zip(starts, attempts):
        before, row = read(s), read(a)
        if any(row.get(k) != v for k, v in before.items()) or row["id"] != a.stem:
            raise ValueError("start mismatch")
        if seen.get(row["slot"]) != row["retry"]:
            raise ValueError("broken retry chain")
        seen[row["slot"]] = row["id"]
        for check in row["checks"]:
            index[check].append(row["id"])
    if set(seen) != set(plan["slots"]):
        raise ValueError("unaccounted slots")
    return [a.relative_to(root).as_posix() for a in attempts], index


def seal(root):
    attempts, index = reconcile(root)
    save(root / "manifest.json", dict(sealed=utc(), attempts=attempts,
         files=hashes(root), coverage=index))
    return sha256((root / "manifest.json").read_bytes()).hexdigest()


def verify(root, digest):
    root = Path(root)
    files = hashes(root)
    if files.pop("manifest.json", None) != digest or not digest:
        raise ValueError("unsealed or manifest mismatch")
    manifest = read(root / "manifest.json")
    if files != manifest["files"] or reconcile(root) != (manifest["attempts"], manifest["coverage"]):
        raise ValueError("evidence mismatch")
    return manifest
