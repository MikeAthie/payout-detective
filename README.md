# Payout Detective

**The dashboard says completed. The recipient says the money never arrived. Should Support send it again?**

Start with a single synthetic payout ID. OpenClaw follows the ID across three read-only sources. Python turns the results into a timeline, cites the records behind each finding and gives the next team specific checks. Nothing can resend a payment, promise a refund, edit a ticket or contact anyone.

[Watch the 88-second demo](demo/Payout-Detective.mp4) · [English captions](demo/Payout-Detective.en.srt) · [Judge setup](docs/setup/README.md) · [Live evidence](docs/evidence/Live.md)

## Follow one payout

For `po_1042`, the internal dashboard shows **completed**. The provider later recorded a **return**. Only the earlier completion update appears in the receipt log through the cutoff. That gap tells Engineering where to look. It does not explain why the update is missing.

> **Keep the ticket open.** Payments Operations should verify the return and merchant re-credit. Engineering should compare delivery attempts with the receipt log. Neither beneficiary credit nor merchant re-credit is established.

See the [three example support notes](docs/evidence/Examples.md) for the full timeline and citations.

## What the demo proves

The captioned film condenses four real OpenClaw runs in separate NVIDIA OpenShell sandboxes. The records are synthetic. A fifth run verified restoration off camera.

| Start | What changed | What happened |
| --- | --- | --- |
| 0:00 | Baseline | The three reads identify the discrepancy and produce the checks above. |
| 0:39 | Hidden provider ID | OpenClaw discovers the new ID and uses it for both downstream calls. The handoff stays the same. |
| 0:49 | Provider outage | The reader returns a valid unavailable response. The return claim disappears. Operations rechecks the provider. |
| 1:04 | Provider read permission | The same tool receives the correct ID. Opening the existing file fails with `EACCES`. Support gets manual review with no financial verdict. |

## How it works

![One payout lookup feeds provider and receipt reads. Python validates the evidence and renders a support note inside OpenShell.](assets/architecture.svg)

1. **Gather.** The only MCP tools are `get_payout`, `get_provider_history` and `find_webhook_receipts`. The first read must finish before the other two use its provider ID.
2. **Decide.** Python checks the actual calls, cutoff, coverage and evidence. Fixed rules determine the findings and handoff.
3. **Explain.** A completed investigation gives OpenClaw a second turn with zero tools. It can propose emphasis, evidence links and a permitted hypothesis. Python checks those choices and writes each sentence. A rejected explanation leaves the verified decisions intact.

The [OpenShell policy](openshell/policy.yaml) limits file and network access. The [security walkthrough](openshell/README.md) covers the permission change, independent probes, failure modes and cleanup.

## Try the offline checks

Use Git and uv in a clean checkout. The first command may download Python and dependencies. No model, gateway or payment credentials are needed for this suite.

```sh
uv sync --locked --python 3.12.12
uv run --offline --no-sync python -m pytest -q tests/test_foundation_package.py tests/test_setup.py
uv run --offline --no-sync python -m pytest -q -rs
```

For a short check after setup, run `uv run --offline --no-sync python -m pytest -q tests/integration/test_investigation.py`. These integrated tests use scripted agent turns with real readers. To run OpenClaw with a local model, follow the [judge guide](docs/setup/README.md). Use `payout-detective po_1042` inside the prepared sandbox.

## Evidence and limits

- [Five recorded investigations](docs/evidence/Live.md) document the demo inputs, timing, decisions and access checks.
- [Separate QA campaign](docs/evidence/QA-Results.md) covers 144 offline attempts, 20 live investigations, six OpenShell controls and the limits of independent grading. Full QA sign-off remains open.
- [Acceptance criteria](docs/planning/acceptance.md) map 46 service checks and six sandbox controls. The optional campaign driver under `tests/qa` depends on its original lab host. The judge walkthrough uses the portable launcher.

## License and credits

[MIT](LICENSE) · [Dependencies, model and prior work](CREDITS.md)

Prepared for the OpenClaw Challenge, Round 2, under **Workshop Wonders** and the **North Pole Security** NVIDIA OpenShell award.
