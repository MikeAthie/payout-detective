# One permission changes who should act

When a provider is unavailable, Payments Operations should check again. When OpenShell blocks the read, Support should review the ticket manually. Both leave the customer waiting, but they send the investigation to different people.

## Check the recording offline

From the repository root, use Python 3.12 or newer. This checks the [public extract](../../demo/evidence.json) in place, without installing packages, accessing a network or starting a model.

```sh
python demo/verify.py
python demo/verify.py --note B
python demo/verify.py --note denied
```

The first command checks all five cases. The other two print recorded CLI output after the same checks. Use `--note A`, `--note F` or `--note restored` to inspect the remaining notes. The status message goes to standard error. An invalid recording exits before printing a note.

| Run | Effective paths / skipped | Independent file probe | Provider reader | Decision |
| --- | ---: | --- | --- | --- |
| A | 16 / 0 | Read | P3 · return | R03 · Verify the return, check merchant re-credit and compare delivery logs |
| F | 16 / 0 | Read | P3 · changed provider ID | R03 · Same handoff as A |
| B | 16 / 0 | Read | U1 · unavailable | R04 · Operations rechecks the provider |
| denied | 15 / 0 | EACCES | EACCES | R02 · No assessment or explanation. Support reviews manually |
| restored | 16 / 0 | Read | P3 · return | R03 · Same handoff as A |

The verifier exits successfully when the recording agrees, including the intentional exit 3 in the denied case. No result authorizes resending the payout.

## What changes in OpenShell

The launcher applies the [normal policy](../../openshell/policy.yaml) in a new sandbox for each run. For the denied case it removes one directory from the read-only list before starting the sandbox.

```diff
  /evidence/internal
- /evidence/provider
  /evidence/ingress
```

**A → denied → restored.** All three used the same image, model, user and baseline records. The file remained present, owned by root, with mode 0444. The sandbox user was UID 1000. Landlock reported ABI 4 with strict enforcement. Under restriction the actual handler received the correct `pid_7K2M` and its file open returned errno 13. An independent probe observed the same denial. Opening for write also failed in all five sandboxes.

The image inventory and both successful baseline reads agree on the 1,013-byte file. Its SHA-256 begins with `67ab6277e128`. The denied probe has a null digest. The hash identifies the input from outside that denied read. The checker compares both recorded effective policies with the repository policy, allowing just the directory removal. The policy hash keys are OpenShell's identifiers for those policies.

**A → F.** The opening model request contained `po_1042` and passed the provider-ID leak check. The provider ID changed in the first lookup. Both downstream calls used the new ID. The analyst instruction and tool-schema digests stayed the same. Each completed investigation offered three tools for gathering and zero for explanation.

**Network controls.** OpenClaw reached the pinned model through the recorder. A separate Python reader probe could not connect. Binary matching may include parent processes, so the [reader guard](../../openshell/reader_guard.py) also blocks sockets in the MCP reader. With the inference relay stopped, the workflow failed without cloud fallback or a provider-outage result. Interruption cleanup was checked separately.

## What a pass establishes

The [checker](../../demo/verify.py) compares all nine synthetic fixture hashes against the image inventory, validates the ID flow, policy change, probe results, observed handler error, routing and restoration, and checks the network and cleanup summaries. A pinned digest covers the full extract after JSON normalization. The [tests](../../tests/test_public_proof.py) include deliberate changes to the evidence, policy and fixtures.

These observations come from the [five-run capture](Live.md) made with build `6e290ef`. The private bundle passed the [full verifier](../../tests/integration/live.py) before extraction. Identical image inventories, model versions and before-and-after reads are recorded once. Notes omit the run identifier and revision line. Sandbox identifiers, process IDs, model messages and host logs stay private.

An offline pass checks consistency against this release. It cannot authenticate a publisher, prove a new sandbox ran or establish that the local kernel enforces the policy.

## Repeat the enforcement test

After [gateway setup and image build](../setup/README.md), run the following on that Linux gateway. This starts three fresh OpenShell sandboxes and needs no model server.

```sh
python3 openshell/qualify.py --image pd:live --probe-series
```

Check for allow, denial and restoration with the original file hash. For live OpenClaw investigations and independent collection, use the [full control procedure](../../openshell/README.md).
