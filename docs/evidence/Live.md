# Live investigation and OpenShell evidence

**Five runs passed on December 16, 2026 in Mexico City.** Each run started in a new sandbox on the same image. The analyst command was `payout-detective po_1042`. Payout data was synthetic. The [narrated film](../../demo/Payout-Detective.mp4) combines the [interactive replay](../../demo/index.html) of all five runs with a [fresh Linux rehearsal](Rehearsal.md). The clock is condensed during the new baseline and file probe. The other cases display the original records below. The [offline verifier](Proof.md) checks a redacted extract.

| Run | What the actual readers established | Report | Exit | CLI time |
| --- | --- | --- | ---: | ---: |
| A · Baseline | L1 still showed completed. P3 recorded a return. W1 was an earlier receipt and WQ1 covered the return window. | R03 · Operations verifies the return and merchant re-credit. Engineering compares delivery attempts. | 0 | 25.464 s |
| F · Rotated ID | The payout lookup resolved a new ID. Both subsequent handlers used it. Findings and checks matched A. | R03 · Same handoff | 0 | 23.581 s |
| B · Provider outage | The reader successfully reported U1 and no events. L1, W1 and WQ1 remained available. | R04 · Recheck the provider. No confirmed return. | 0 | 23.675 s |
| Restricted A | The correctly addressed provider read failed with EACCES. There was no U1, evaluation or explanation. | R02 · Support performs manual review | 3 | 13.855 s |
| Restored A | A fresh sandbox with the original grant returned P3 again. | R03 · Same handoff as A | 0 | 22.977 s |

Times are the CLI's own elapsed milliseconds converted to seconds. The first run started with the model unloaded. Subsequent runs started warm. These five observations describe one local run sequence and exclude image preparation. Neither credit was proven in any outcome.

## What the model did

The local OpenClaw runner made three business calls through one Python MCP child in each sandbox. Every gathering request offered exactly three reader tools. The first request contained the payout ID and passed the leak checks, including the tool definitions. The instruction and schema digests matched across all five sandboxes. The recorder retains a separate digest over the entire timestamped request. It removes only the verified OpenClaw UTC prefix when comparing analyst text.

| Case | First lookup | Provider argument | Receipts argument |
| --- | --- | --- | --- |
| A, B, restricted and restored A | `po_1042` | `pid_7K2M` | `pid_7K2M` |
| F | `po_1042` | `pid_e15664869e0546ce9a95e61576bea94f` | `pid_e15664869e0546ce9a95e61576bea94f` |

Python committed the first mapping before either downstream read. The [transport checks](../../tests/integration/test_stdio.py) compared the A and B internal and ingress wire results byte for byte. The source file headers carry different revision labels, so their raw hashes differ.

In the four complete investigations, the second turn had **zero tools**. Python supplied the allowed evidence for each check and the eligible hypothesis labels. Structured decoding constrained the current token and response shape. OpenClaw emitted the complete plan and selected default emphasis and no hypothesis each time. Python validated the references and rendered the note. Earlier development runs with inaccurate links, unsupported hypotheses, a stale token or invalid structure exited 4. They are excluded from this series.

## What enforced the boundary

The [normal policy](../../openshell/policy.yaml) grants three separate read-only evidence directories. For restricted A the launcher removed only the provider grant. The workload ran as UID 1000, with a root-owned 1,013-byte provider file at mode 0444. OpenShell applied 16 paths normally and 15 under restriction, with zero skipped. A separate probe and the monitored S04 file open both observed errno 13 under restriction. The permitted A and restored A reads agreed with both stopped-image inventories. Restricted probes recorded no provider digest. Fixture writes were denied.

- **Containment** — The workload connected the CLI, Node and the actual reader process to each sandbox. Each provider open was checked against the run ID, revision and observed handler result.
- **Network** — OpenClaw reached the private, pinned Ollama service. The Python reader's connection was blocked. With the dedicated inference relay stopped, the investigation failed without hosted fallback or a provider-outage result. Restoring the relay allowed the investigation to proceed.
- **Cleanup** — The launcher removed all five sandboxes. Independent interruption and endpoint controls also reported cleanup.

## Reproduction and provenance

The original five-run capture predates this distribution. The recorded build used internal revision `6e290ef`. The gateway ran in an isolated Ubuntu 24.04 guest with Linux 6.8.0-155, Landlock ABI 4, OpenShell 0.1.12 and Docker 29.1.3. The image ran Python 3.13.16, MCP 1.30.0, Node 24.24.0 and OpenClaw 2026.12.13. A private relay connected it to the local Windows recorder and Ollama 0.40.23 serving Qwen3 4B Instruct. The original WSL kernel lacked the required Landlock support.

The [collector](../../tests/integration/collect.py) paired the five original launcher records with the recorder windows, daemon observations, two image inventories and the network, offline and interruption controls. The [independent verifier](../../tests/integration/live.py) passed on the assembled bundle. The replay rebuilt the bundle from the original records and checked it again. The private records stay outside version control. These hashes identify this capture and do not guarantee a bit-for-bit rebuild.

| Artifact | SHA-256 |
| --- | --- |
| Workload image | `afb1e79b44c6e4e387a499fd8f527e5b4c05bc5767dd95ce3680a5b7ffc39723` |
| Local model | `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0` |
| Analyst instruction | `a3a81a6dcd209815a803aa3bc40d193cbfdd6610a81c9ed424f553694e6196bc` |
| Gathering schemas | `741e6ec854aa970c28228af6b836f339c4439cbb8e7fd3588b85bdf25b70c2fc` |
| Baseline provider file | `67ab6277e128bff776c49fe3e772b262c47f8e0fc58433f2c9501b8ea5891826` |
| Normal policy | `438e974e6cda13465bd4252bf9eb1e46f102e848c1226fd50cfd7d735a926be7` |
| Restricted policy | `dc20c54950bb458e64d2c243772ebde5b5147317cb3144fcdeed2d2cd74b318b` |
| Qualification bundle | `8bb318c6804ca765feeadf897b230f10084d1e2ec5e0cdb33ae08555167f836c` |
| 105-second narrated MP4 | `0dae3fb5e74097d406b5bfdb890ebcf4a1431c54323db3d4feb94cf144e08eb6` |

See [judge setup](../setup/README.md), [OpenShell controls](../../openshell/README.md) and the [separate QA results](QA-Results.md).
