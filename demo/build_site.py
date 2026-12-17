"""Build a self-contained site from verified recordings. No publishing step."""
import argparse
import json
from pathlib import Path
import shutil

from demo import benchmark, verify

ROOT = Path(__file__).resolve().parents[1]
ASSETS = (
    "index.html", "demo/site.css", "demo/file.svg", "demo/site.js", "demo/records.js",
    "demo/Payout-Detective.mp4", "demo/Payout-Detective.en.srt",
    "demo/index.html", "demo/trial.html",
)


def checked_script():
    capture = verify.read(ROOT / "demo/evidence.json")
    verify.verify(capture, ROOT)
    payload = {"runs": capture["runs"], "benchmark": benchmark.summarize(benchmark.load_rows())}
    # A local script works from file:// without a fetch or a local server.
    return "const recording = " + json.dumps(payload, indent=2, sort_keys=True) + ";\n"


def build(destination):
    source = ROOT / "demo/records.js"
    if source.read_text(encoding="utf8") != checked_script():
        raise ValueError("Stale browser data. Verify the capture before refreshing records.js.")
    for name in ASSETS:
        p = ROOT / name
        if not p.is_file() or p.resolve() != p:
            raise ValueError(f"Missing or indirect site asset {name}")
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "demo").mkdir()
    for name in ASSETS:
        shutil.copyfile(ROOT / name, destination / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("directory", type=Path, nargs="?", help="A new, unused output folder")
    choice.add_argument("--refresh", action="store_true", help="Refresh only the generated browser data")
    args = parser.parse_args()
    if args.refresh:
        (ROOT / "demo/records.js").write_text(checked_script(), encoding="utf8", newline="\n")
    else:
        build(args.directory)
        print(f"Open {args.directory / 'index.html'} in a browser.")
