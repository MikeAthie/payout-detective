# Linux rehearsal of the public workload

The judge build ran on an isolated disk overlay using the existing Ubuntu gateway base and cached Docker layers. We built a new workload image from the public source. The application, fixtures, build recipe and OpenShell launcher came from the public candidate. The [original run series](Live.md) and the [20-run campaign](Benchmark.md) are separate measurements.

## What was checked

- Public source snapshot `a64c393`. The release kept the same application, runtime, policies, launchers, lockfile and Docker inputs. The new demonstration and proof tools live outside the sandbox image.
- Ubuntu 24.04, Linux with Landlock ABI 4, 8 vCPUs, 14 GiB RAM, Docker 29.1.3, OpenShell 0.1.12. Gateway mutual TLS was enabled. Locked setup used CPython 3.12.12. All 84 setup, foundation and OpenShell checks from that snapshot passed on Windows and Ubuntu.
- Image `sha256:c46fa69f4dda3457a7e92cc61b9ecf456a4122ef24a306692bab19a948d71e8a`. It contains OpenClaw 2026.12.13, Node 24.24.0, Python 3.13.16 and MCP 1.30.0. The Qwen3 4B Instruct model digest matched the original capture.

## Policy enforcement without a model

Two runs of `python3 openshell/qualify.py --image pd:lab2 --probe-series` exercised six fresh sandboxes. The second run supplied the film’s permission check. The demo uses the local tag `pd:lab2` while the [judge guide](../setup/README.md) uses `pd:live`.

| Provider grant | Applied / skipped | Independent read | Write |
| --- | --- | --- | --- |
| Normal | 16 / 0 | Original bytes | Blocked |
| Removed | 15 / 0 | EACCES | Blocked |
| Restored | 16 / 0 | Same SHA-256 as the original | Blocked |

All six reported cleanup. The provider file remained root-owned at mode 0444. The workload used UID 1000. Its file hash before and after restoration was `67ab6277e128bff776c49fe3e772b262c47f8e0fc58433f2c9501b8ea5891826`.

## Single-host CPU trial

The Linux guest ran its own Ollama 0.40.23 instance and the project recorder with cloud inference disabled. Interruption cleanup, the model connectivity and reader denial checks, endpoint shutdown with no cloud fallback, and network restoration passed. The cold baseline failed. No tool handler ran before the 180-second gathering deadline. Exit 3 withheld the verdict, skipped explanation and cleaned up. This was an inference timeout. It was neither a provider response nor evidence of a policy denial.

A separate preload of the pinned model took 33.609 s. The daemon confirmed that the model was resident. With the model preloaded, the second CPU-only run completed the internal and provider reads but missed the receipt lookup before the same deadline. It produced no verdict. Neither CPU run qualifies this configuration for the live walkthrough.

## GPU-backed run

The same guest and workload image connected through the dedicated private relay to a Windows model host with an NVIDIA RTX 3070. The fresh baseline reached both downstream readers, found P3 and assigned the same three follow-ups as the original baseline. Only the baseline and a separate three-sandbox probe from this rehearsal appear in the film. The visual panels summarize actual command output. The remaining five-case replay comes from the earlier capture. The 34.33 s median at the end of the film comes from the separate 18 completed business cases.

### Results from the fresh image

| Input or policy | CLI time | Provider result | Applied / skipped | Decision | Exit |
| --- | ---: | --- | --- | --- | ---: |
| Baseline | 70.659 s | Return | 16 / 0 | R03 · Three follow-up checks | 0 |
| Rotated ID | 84.214 s | Return under the new ID | 16 / 0 | R03 · Same checks | 0 |
| Provider outage | 64.413 s | Unavailable | 16 / 0 | R04 · Operations rechecks | 0 |
| Provider read denied | 35.187 s | EACCES | 15 / 0 | R02 · Manual review | 3 |
| Access restored | 63.512 s | Return | 16 / 0 | R03 · Original checks | 0 |

The baseline started cold. The remaining four started warm. All five records confirmed cleanup and the reader network restriction. The denied run skipped explanation. The other four accepted their structured explanations. The provider file matched before and after restoration. All five result files were opened locally in the judge interface. The table reports CLI wall time, excluding the host launcher. These timings describe this rehearsal and should not be pooled with the earlier benchmark.

The [collector and independent verifier](../../openshell/README.md#3-check-the-record) passed on Ubuntu and Windows for this new GPU-backed series. The Linux and Windows qualification records were byte-identical after CRLF normalization. SHA-256 with LF line endings was `136a5042fe505004264723168a0d18f1bb2f2bb5f8fc2e8a96d3c245e7fadf18`. This identifies the private capture. It does not authenticate the operator or predict the digest of another run.

The model endpoint was then taken offline for a separate control. The investigation stopped with no cloud fallback and no false provider-outage finding. A fresh connectivity check passed after recovery. The interruption control also confirmed cleanup. The OpenShell network policy and additional Python socket guard are described in the [security proof](Proof.md).

Review the [OpenShell runbook](../../openshell/README.md) for the probe, five investigations, collector and independent checks.
