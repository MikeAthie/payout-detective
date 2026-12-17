# Try Payout Detective

A support analyst has one disputed payout ID. The dashboard says completed. Which record changes the investigation, and who should check it next?

**Start here.** [Read the sample support notes](../evidence/Examples.md) or run the offline checks below. For a real investigation, use the OpenShell path. All inputs are synthetic. No payment credentials, merchant login or hosted model subscription are needed.

## Choose a demonstration

- **Browser.** Extract the repository and open [the standalone website](../../index.html) locally. Use [the detailed replay](../../demo/index.html) for live imports. Select a case, open the full note and inspect the security proof. Use the live option only after configuring a separate host. Import a launcher result locally to inspect a new investigation.
- **Recorded evidence.** Run `python demo/verify.py` with Python 3.12 or newer, or add `--note restored` for the handoff. [What it checks](../evidence/Proof.md).
- **Actual policy enforcement.** With an isolated Linux host, go to section 2. The three-sandbox probe requires no model download. Run sections 3 and 4 for OpenClaw with inference.

## 1. Run the offline checks

Use a fresh checkout with Git and [uv 0.9.29](https://github.com/astral-sh/uv/releases/tag/0.9.29). Start at the repository root in a clean shell without an active virtual environment, custom uv environment path or opt-in runtime probes. The first command may download CPython and locked packages. Subsequent commands run offline. Stop at the first unexpected failure.

```sh
uv sync --locked --python 3.12.12
uv run --offline --no-sync python -m pytest -q tests/test_foundation_package.py tests/test_setup.py
uv run --offline --no-sync python -m pytest -q -rs
```

- The package requires Python 3.12 or newer. The explicit Python version keeps the rehearsal independent of the default interpreter. The [lockfile](../../uv.lock) pins the dependencies.
- Expect exit 0. Three host probes normally skip when the local model and OpenClaw runtime have not been enabled. Investigate additional skips.
- The integration tests use scripted agent turns with the real evidence readers. They cover conflicting statuses, incomplete logs, changed IDs, invalid explanations and interruptions. Testing live model choices and enforcing file permissions require the next steps.

To run an investigation after setup with scripted agent turns, use `uv run --offline --no-sync python -m demo.investigate A`. This runs the CLI and the MCP readers and prints their checked note. Replace A with B for a provider outage. The [benchmark](../evidence/Benchmark.md) explains what we measured.

To repeat the offline checks against a clean copy of the current Git commit, run the [rehearsal script](reproduce.py). It exports `HEAD`, creates a new virtual environment, runs the three commands above and removes its temporary copy.

```sh
uv run --no-project --python 3.12.12 python docs/setup/reproduce.py
```

## 2. Prepare an isolated gateway

The [recorded series](../evidence/Live.md) used an Ubuntu 24.04 x86-64 virtual machine for OpenShell and a Windows host for local inference. The [Linux rehearsal](../evidence/Rehearsal.md) used a fresh build and repeated the permission cycle independently of the model. We also tested running the model directly in an eight-vCPU, 14 GiB Linux VM. Both the cold and preloaded CPU baselines hit the gathering deadline and withheld the verdict. For the measured GPU route, use the [split-host instructions](../../openshell/README.md#optional-split-host-route) and start the model on the Windows GPU host. Section 3 shows the Linux commands for hosts with sufficient inference capacity. Keep the original deadlines and policy checks enabled.

| Component | Reference environment |
| --- | --- |
| Gateway | Linux 6.8, Landlock ABI 4, Docker Engine 29.1.3, NVIDIA OpenShell CLI and gateway 0.1.12, Python 3.12 |
| Workload | Python 3.13, Node 24.24.0, OpenClaw 2026.12.13 and the locked Python package in the same sandbox |
| Local inference | Ollama 0.40.23 with Qwen3 4B Instruct, a 16,384-token context and one request at a time |
| Resources | The gateway VM had 4 vCPUs, 7 GiB RAM and a 28 GiB virtual disk. The separate inference host had an 8 GiB GPU. Allow about 2.5 GB for the [model](https://ollama.com/library/qwen3:4b-instruct), plus images and build cache. Minimum hardware requirements remain unknown. The tested single-host CPU configuration did not finish within the deadline. |

On the Linux host, follow [gateway installation and preflight](../../openshell/README.md#install-and-check-the-gateway). With a connected local gateway, use the [workload recipe](../../openshell/Dockerfile) to build one image. Initial downloads include base images, Node packages and Python dependencies. Use the same image for every case. The [build filter](../../.dockerignore) limits the image to the application, its runtime components and nine synthetic files for A, B and F.

```sh
python3 openshell/qualify.py --help
docker build -t pd:live -f openshell/Dockerfile .
docker image inspect pd:live --format '{{.Id}}'
python3 openshell/qualify.py --image pd:live --probe-series
```

Save the image ID. Look for three distinct sandboxes, one unchanged image and confirmed cleanup. The independent probe should read the provider file, get `EACCES` when the read permission is removed, then read the original bytes after restoration. Stop if a file is missing, a write succeeds or a policy path is skipped.

## 3. Start local inference

**Windows GPU with an Ubuntu gateway.** Use the [split-host route](../../openshell/README.md#optional-split-host-route) for the portable installer, pinned model store, recorder and private relays. Prepare both checkouts with the locked sync in section 1. After relay setup, continue with section 4 for the short demo or [capture and verify a series](../../openshell/README.md#capture-and-verify-a-series) for all controls.

**Single Linux host only.** Use a dedicated account with a clean home and no ambient credentials. Reserve loopback ports 21434 for the local model and 11434 for the recorder. Keep both private. Use a dedicated model store containing only the pinned model. Open three terminals at the project root.

**Terminal 1.** Start [Ollama](https://docs.ollama.com/cli) in the foreground with hosted inference disabled.

```sh
export OLLAMA_MODELS="$HOME/payout-detective-models"
export OLLAMA_HOST=127.0.0.1:21434 OLLAMA_NO_CLOUD=1
export OLLAMA_CONTEXT_LENGTH=16384 OLLAMA_NUM_PARALLEL=1
export OLLAMA_GO_TEMPLATE=0 OLLAMA_KEEP_ALIVE=1m
ollama serve
```

**Terminal 2.** Download the model once, then inspect its identity.

```sh
export OLLAMA_HOST=127.0.0.1:21434
ollama pull qwen3:4b-instruct
curl -fsS http://127.0.0.1:21434/api/tags
```

The only model should be `qwen3:4b-instruct` with digest `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`. A tag can move. Stop if the digest differs. Use a fresh inventory path for each series. The [recorder](../../runtime/openclaw/record.py) checks the model and cloud setting before listening. It logs request digests and tool metadata, never the complete messages or responses.

```sh
mkdir -p .runs
python3 runtime/openclaw/record.py --log .runs/inventory.jsonl
```

**Terminal 3.** Choose one of the following paths. For the full evidence review, go directly to [capture and verify a series](../../openshell/README.md#capture-and-verify-a-series). For the shorter demonstration, continue below.

## 4. Watch the decision change

Run these commands individually on the gateway. A new sandbox receives the same analyst request, `payout-detective po_1042`, each time. The host selects the input and policy outside the prompt. Inspect each JSON record before moving to the next case. The fourth command should exit 3.

```sh
python3 openshell/qualify.py --image pd:live --case A
python3 openshell/qualify.py --image pd:live --case F
python3 openshell/qualify.py --image pd:live --case B
python3 openshell/qualify.py --image pd:live --case denied
python3 openshell/qualify.py --image pd:live --case restored
```

| Case | What to look for | Exit |
| --- | --- | ---: |
| A · Baseline | L1 still shows completed. P3 records a return. WQ1 found no matching return receipt in the covered window. Operations checks the return and re-credit. Engineering compares delivery attempts. | 0 |
| F · Rotated provider ID | The opening request omits the provider ID. The internal lookup supplies the changed ID. Both downstream calls use it. The handoff matches A. | 0 |
| B · Provider outage | The history reader succeeds with an unavailable response, U1. L1, W1 and WQ1 remain available. Operations rechecks the provider. | 0 |
| Restricted A | The provider file still exists. The correct lookup reaches it, but the operating system returns `EACCES`. No financial verdict or explanation. Support reviews manually. | 3 |
| Restored A | The original permission is restored in a fresh sandbox and the baseline findings and checks return. | 0 |

Read `stdout` for the support note, `result` for the calls, decisions and stages, and `cleanup` for teardown. A successful investigation should offer exactly three read-only tools during gathering and zero for the structured explanation. Python validates those choices and writes the note. No outcome authorizes a resend, refund or ticket change. Stop the dedicated recorder, model and any split-host relays with Ctrl+C when finished.

## Troubleshooting

| Symptom | Next check |
| --- | --- |
| Locked sync or import fails | Check the selected revision, access to the Python and package downloads, and any environment overrides. Repeat locked sync before using `--no-sync`. |
| Gateway or strict policy check fails | Inspect [kernel and gateway requirements](../../openshell/README.md#install-and-check-the-gateway). Keep strict enforcement enabled and use a compatible Linux host. |
| The recorder cannot start | Check both loopback ports, the model digest and the daemon cloud setting. Use the [network controls](../../openshell/README.md#capture-and-verify-a-series) to distinguish connectivity from an unavailable provider. |
| Exit 2 or 3 | An unresolved attempt needs clarification (2). Incomplete gathering needs manual review (3). Verify the handler error and independent probe before attributing a failure to OpenShell. |
| Exit 4 or 5 | A rejected or failed explanation preserves the verified decisions with a warning (4). A setup or cleanup error takes priority (5). Neither establishes a successful live demonstration. |
