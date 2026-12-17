# Payout Detective

> “The dashboard says completed. My supplier hasn’t been paid. Should I send it again?”

**Keep the ticket open. Do not resend the payout or promise a refund.** The provider recorded a return two days after the completion update. The available evidence confirms neither payment to the supplier nor a credit back to the merchant.

Start with one synthetic payout ID. OpenClaw discovers a second ID and follows it across three read-only sources. Python checks the records, reconciles the timeline and renders a support note with an owner for every follow-up. The assistant cannot transfer funds or change a ticket.

[Watch the narrated demo](demo/Payout-Detective.mp4) · [English captions](demo/Payout-Detective.en.srt) · [Sample notes](docs/evidence/Examples.md) · [Judge setup](docs/setup/README.md)

## Try a ticket

**No installation.** Download the source ZIP, extract it and open the root [index.html](index.html) locally in a browser. Select **Replay investigation** or jump to **OpenShell proof**. Choose a case to inspect the calls and support note. The film’s permission test starts at **0:59**. Use [the detailed viewer](demo/index.html) for local imports. GitHub displays HTML as source. Replay uses five real, previously recorded OpenClaw investigations with synthetic inputs. The live option provides terminal commands for a configured Linux host and a local result importer. No file is uploaded.

| Change | What the reader establishes | Who acts |
| --- | --- | --- |
| Baseline | A return appears. No matching return receipt appears in the covered window. | Operations checks the return and re-credit. Engineering compares delivery logs. |
| Hidden provider ID rotated | Both downstream requests use the new ID. | Same handoff. |
| Provider unavailable | The tool succeeds and reports unavailability. | Operations rechecks the provider. |
| One read grant removed | The tool receives the right ID. Opening the file fails with `EACCES`. | Support reviews manually. No financial verdict. |
| Read grant restored | The same bytes and the same return come back. | The original three checks return. |

## Verify the NVIDIA OpenShell result

![OpenShell grants read-only access to three evidence directories. A relay connects the agent to the private model host. Removing the provider grant blocks the file open.](assets/security.svg)

**With Python 3.12 or newer** you can check the sanitized capture, see the original note and recalculate the separate QA benchmark without installing anything.

```sh
python demo/verify.py
python demo/verify.py --note denied
python demo/benchmark.py
```

The [evidence checker](docs/evidence/Proof.md) verifies the extract’s consistency. To test actual enforcement, [build the workload and run the three-sandbox probe](docs/setup/README.md#2-prepare-an-isolated-gateway). It works before starting the model. The [security walkthrough](openshell/README.md) covers live inference, network controls and teardown.

## Standalone website

The website runs directly from disk, including the chapter player, permission comparison and review exercise. Its five cases are recorded. For a live result, follow [judge setup](docs/setup/README.md) and use the detailed viewer locally. Keep launcher JSON private.

To create a separate static folder with Python 3.12 or newer, run `python -m demo.build_site dist/website` at the repository root. Choose a new output path. This checks the evidence and benchmark before copying only the nine site files. Open `dist/website/index.html`. No server or build service is required. The builder never publishes. If the verified public extracts change, regenerate [the browser data](demo/records.js) with `python -m demo.build_site --refresh` and rerun the tests.

## Run the workflow offline

With Git and uv, install the locked packages, then run the real CLI and readers with scripted agent turns. The example runs offline after setup. It prints a validated support note. Replace `A` with `B` to simulate an outage or try `C` through `F`. Live model decisions and permission checks require the [Linux setup](docs/setup/README.md).

```sh
uv sync --locked --python 3.12.12
uv run --offline --no-sync python -m demo.investigate A
```

![The first lookup supplies the provider ID. Two downstream reads support the findings. Python validates the explanation and renders the note.](assets/architecture.svg)

1. **Gather.** OpenClaw must call `get_payout` before passing its result to `get_provider_history` and `find_webhook_receipts`. The opening request omits the provider ID.
2. **Decide.** Python checks the actual calls, evidence, time window and coverage. Fixed rules determine the findings, ownership and actions.
3. **Explain.** A completed investigation gives OpenClaw a second turn with zero tools. It can select emphasis, evidence links and a permitted hypothesis. Python validates each choice. A rejected explanation preserves the findings and handoff.

## What we measured

In [three rounds of six synthetic cases](docs/evidence/Benchmark.md), 18 single-ID investigations made 54 reader calls and produced 18 notes with 42 assigned checks. Median CLI time was 34.33 seconds including model wait and excluding sandbox preparation. No human time savings were measured. Open [demo/trial.html](demo/trial.html) locally for an optional timed comparison.

- [Five live investigations](docs/evidence/Live.md) document the original capture, case inputs and controls.
- [Blind QA](docs/evidence/QA-Results.md) covers 144 offline attempts, 20 live investigations including two policy controls and the limits of independent grading. Overall verification remains incomplete.
- [Acceptance criteria](docs/planning/acceptance.md) map the service and sandbox checks. The optional historical QA driver needs the original lab. Use the judge guide for reproduction.

## Run the tests

The first command may download Python and dependencies. No model, gateway or payment credentials are needed.

```sh
uv sync --locked --python 3.12.12
uv run --offline --no-sync python -m pytest -q tests/test_foundation_package.py tests/test_setup.py
uv run --offline --no-sync python -m pytest -q -rs
```

## License and credits

[MIT](LICENSE) · [Software, model, media and prior work](CREDITS.md)

Prepared for the OpenClaw Challenge, Round 2 · **Workshop Wonders** and **North Pole Security**.
