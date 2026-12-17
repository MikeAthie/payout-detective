# Verify NVIDIA OpenShell enforcement

Can the same reader, using the correct provider ID, open the same file after one permission changes? The [recorded investigation](../docs/evidence/Live.md) compared the application’s actual file access with independent probes. This guide explains how to repeat the comparison on an isolated host with synthetic data.

For a quick demonstration, follow [the setup guide](../docs/setup/README.md). For an independently checked record, use the capture sequence below in place of the five individual demo commands.

## Install and check the gateway

Use a dedicated x86-64 Linux environment. The Docker route needs Docker Engine 28 or later, working seccomp notifications and Landlock ABI 3 or later. The tested WSL 2 kernel exposed ABI 1. An Ubuntu 24.04 VM running Linux 6.8.0-155, ABI 4 and Docker 29.1.3 passed the probes. Check the [OpenShell installation requirements](https://docs.nvidia.com/openshell/v0.1.12/about/installation) and [runtime options](https://docs.nvidia.com/openshell/v0.1.12/how-it-works/sandboxes/runtimes).

Run from the repository root on the gateway host, where your account has access to the isolated Docker engine. Verify the Docker server and Linux kernel capabilities directly.

```sh
docker version
docker info --format '{{.OSType}} {{.KernelVersion}} {{.SecurityOptions}}'
python3 -c 'import ctypes; print("Landlock ABI", ctypes.CDLL(None).syscall(444,0,0,1))'
```

The launcher expects OpenShell 0.1.12. The [Linux package](https://github.com/ai-openshell/openshell/releases/tag/v0.1.12) includes a matching Docker compute driver. On a fresh Ubuntu host with a systemd user session and port 17670 free, download the package in a temporary directory and check its checksum before installing. Run each command separately and stop on error.

```sh
curl -fLO https://github.com/ai-openshell/openshell/releases/download/v0.1.12/openshell_0.1.12-1_amd64.deb
echo '569556584c17f2a4e79a99ccf2ab0699a513819f640913b204715966ff1d7384  openshell_0.1.12-1_amd64.deb' | sha256sum -c -
sudo apt-get install ./openshell_0.1.12-1_amd64.deb
systemctl --user start openshell-gateway
openshell gateway add https://127.0.0.1:17670 --local --name pd
openshell status
```

Require a connected local gateway with mutual TLS, the Docker driver and the same Docker daemon the launcher will inspect. Wait for the supervisor and sandbox runtime images. Our isolated VM used a transient systemd unit with the Docker driver explicitly selected. It lacked a systemd user session.

Return to the project root and validate the [policy](policy.yaml). The launcher rejects unknown cases and fails if it cannot establish strict policy enforcement.

```sh
openshell policy lint openshell/policy.yaml
python3 openshell/qualify.py --help
```

Continue with [building the workload, checking its read permissions and starting the model](../docs/setup/README.md#2-prepare-an-isolated-gateway). Build once for the series. Base image digests and the OpenClaw version are pinned. npm resolves transitive dependencies at build time, so a new build may have a different image digest.

## What the policy protects

![OpenShell security boundary, remote inference route and provider permission change](../assets/security.svg)

The [public evidence checker](../docs/evidence/Proof.md) is the fastest route to inspect the five cases. See the [fresh Linux rehearsal](../docs/evidence/Rehearsal.md) for actual host results.

- Each fresh sandbox runs the CLI, OpenClaw and one MCP child as the unprivileged sandbox user. The workload has no host checkout mount or payment credentials. Temporary state lives under `/sandbox`. The policy permits output to `/dev/null`.
- Separate read-only grants cover `/evidence/internal`, `/evidence/provider` and `/evidence/ingress`. The restricted run removes only the provider directory grant. [The launcher](qualify.py) checks strict Landlock startup and compares effective grants before cleanup.
- The policy grants the Node runtime access to the private recorder at `host.openshell.internal:11434`. Permitted requests are `GET /api/tags`, `POST /api/show` and `POST /api/chat`. Binary matching can include parent processes. The [reader guard](reader_guard.py) independently blocks socket access in the Python reader and observes the actual provider file open.
- Three gathering tools read synthetic records. The explanation turn has zero tools. The network controls, policy probes and host collector run independently of the agent.

### Optional split-host route

On one Linux host, keep the recorder and Ollama on the gateway's loopback interface. The measured demo used an isolated QEMU guest with user networking under WSL and separate Windows loopback services. For that route, keep both machines on synchronized UTC clocks. Configure the same model and recorder on Windows. Use the [relay](relay.py) only in that topology.

On the Windows host, place the portable Ollama distribution in `ollama` and the pinned model store in `instruct` under the dedicated runtime root used by [serve.ps1](../runtime/openclaw/serve.ps1). Check the model digest and dedicated port assignments in [judge setup](../docs/setup/README.md#3-start-local-inference). In PowerShell 7 from the project checkout, run the first command in a separate terminal. Run the other two in a second terminal with a fresh inventory filename. Do not also run the Linux daemon and recorder on those ports.

```powershell
./runtime/openclaw/serve.ps1

New-Item -ItemType Directory -Force -Path .runs | Out-Null
python runtime/openclaw/record.py --log .runs/inventory.jsonl
```

Run the first command in WSL from a checkout accessible to Windows. Replace the example interpreter with a trusted Windows Python executable reachable from WSL. Run the second command inside the guest from the same revision. Leave each running in a separate terminal.

```sh
python3 openshell/relay.py wsl /mnt/c/path/to/python.exe
python3 openshell/relay.py guest
```

The route goes from guest loopback 11434 through QEMU's `10.0.2.2` alias to WSL loopback 31434. A Windows subprocess connects to the Windows recorder on loopback 11434. Ollama stays on 21434. The relay forwards bytes without retaining requests. No public listener or guest port forwarding is needed.

## Capture and verify a series

The following Bash commands assume the single-host layout. Use a clean checkout with the locked Python environment, a connected gateway, one immutable `pd:live` image and a dedicated recorder at `.runs/inventory.jsonl`. Run from the project root, with no other investigations active. Keep diagnostics local. The [collector](../tests/integration/collect.py) and [verifier](../tests/integration/live.py) use Python assertions. Leave optimization disabled.

### 1. Check interruption, connectivity and restoration

Start a fresh evidence directory. Run each block in the same Bash shell. Stop at an unexpected exit or failed teardown.

```bash
set -eu
umask 077
dest=$(mktemp -d .runs/qualification-XXXXXXXX)
printf 'Evidence directory %s\n' "$dest"
python3 openshell/qualify.py --image pd:live --control interrupt > "$dest/interrupt.json"
python3 openshell/qualify.py --image pd:live --control network > "$dest/network.json"
```

The interruption control must report cleanup. The network control requires Node to reach the pinned model and an independent Python request to receive `EACCES`.

Now stop only this run's dedicated recorder with Ctrl+C, leaving Ollama running. For the split-host route, stop just the guest relay instead. Run the following control while that endpoint is unavailable.

```bash
python3 openshell/qualify.py --image pd:live --control offline > "$dest/offline.json"
```

A passing control emits a record with **CLI exit 3** and no fallback. The control wrapper itself exits 0. This is an inference failure before gathering. Restore the recorder or relay with its original command. Check connectivity again, then hash the nine source files in a stopped container created from the image.

```bash
python3 openshell/qualify.py --image pd:live --control network > "$dest/network_restored.json"
python3 tests/integration/collect.py --snapshot pd:live > "$dest/image_before.json"
```

### 2. Run five fresh sandboxes

The host observes the daemon's model residency immediately before each run. Only `denied` should return 3. Its JSON must contain the application result and evidence of a real permission denial. Each other case must return 0. The collector verifies the order and timestamps.

```bash
for run in A F B denied restored; do
  python3 tests/integration/collect.py --daemon-state 21434 > "$dest/state_$run.json"
  status=0
  python3 openshell/qualify.py --image pd:live --case "$run" > "$dest/$run.json" || status=$?
  expected=0
  if [ "$run" = denied ]; then expected=3; fi
  printf '%s returned %s\n' "$run" "$status"
  test "$status" = "$expected"
  test -s "$dest/$run.json"
done
python3 tests/integration/collect.py --snapshot pd:live > "$dest/image_after.json"
```

For the split-host route, run the daemon-state observation on the Windows model host immediately before launching each individual case in the guest. Replace only the loop above with those five manual pairs. Keep both image snapshots on the guest, with the second snapshot taken after the restored run. In PowerShell 7, assign `$run` the current case name. Use a fresh local directory and repeat this command for each case.

```powershell
uv run --offline --no-sync python -m tests.integration.collect --daemon-state 21434 > ".runs/state_$run.json"
```

After the series, place the five daemon observations, the recorder inventory, the five launcher records, the `network`, `offline` and `interrupt` controls and both snapshots on the review host. Preserve the case names. Keep `network_restored.json` as a separate connectivity check. Use the directory containing the records as `$dest` and the actual inventory path in the next commands.

### 3. Check the record

Stop the dedicated recorder and relay processes before review. Stop the dedicated model daemon when finished. The collector creates a new `qualification.json` only after validation. An existing bundle is never overwritten.

```bash
uv run --offline --no-sync python -m tests.integration.collect "$dest" --inventory .runs/inventory.jsonl
uv run --offline --no-sync python -m tests.integration.live "$dest/qualification.json"
```

Both commands should exit 0. Review the original launcher and recorder outputs alongside the bundle. A structurally consistent file alone cannot authenticate its origin.

| Comparison | Required observations |
| --- | --- |
| A versus F | The first request omits the provider ID. Both downstream calls use the new mapping after the internal lookup. Findings and checks agree. |
| A versus B | Local evidence agrees. The history reader returns a valid unavailable response, U1. Operations must recheck the provider. |
| A versus restricted A | The same file, image, user, provider ID and model are present. Only the read grant changes. The independent probe and actual reader both receive `EACCES`. Support receives a manual review without a financial verdict. |
| A versus restored A | A new sandbox with the original policy sees the same provider hash, findings and ordered handoff. |

A missing file, changed model, wrong ID, skipped policy path, unconfirmed cleanup or missing observation leaves the demonstration unqualified. Preserve the original failure before starting a new series.
