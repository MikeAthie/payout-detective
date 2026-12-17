# What one analyst request produces

The input is one internal payout ID. An analyst working from the three source records would need to find the provider ID, obtain provider history, find the receipts, align their timestamps and identify the next team. The application performs those lookups and proposes a cited handoff. The analyst retains the customer decision.

## Automated benchmark

Run `python demo/benchmark.py` from the repository root. It reads [20 sanitized observations](../../demo/benchmark.json) from the [separate blind campaign](QA-Results.md). It checks that each slot occurs once, that the payout lookup comes first, that the downstream calls agree on an ID and that the ordered actions and exit codes fit the case. The stored mapping flag summarizes equality of the downstream arguments. The [five-run extract](Proof.md) provides the explicit argument values for a different run series.

| Measured work | Six cases × three rounds |
| --- | ---: |
| Single-ID requests with a complete note | 18 |
| Read-only lookups | 54 |
| Ordered follow-up checks assigned | 42 |
| Median CLI time | 34.330 s |
| Range | 26.682–64.679 s |

A changed receipt changes the work. For baseline A, Engineering checks delivery attempts. For D, the search stops a minute before the return, so Engineering checks coverage. For E, the matching receipt exists, so Engineering traces processing. Operations still verifies the return and merchant re-credit in all three.

These 18 runs include one cold start. The original 20 also include a restricted run and a restoration run. The separate 34.359 s median describes all 19 warm observations, including those controls. Timings include model wait, exclude sandbox startup and reflect concurrent lab activity. The repeated synthetic scenarios measure consistency and output volume. They do not establish human time savings, production accuracy or an SLA.

## Optional local review exercise

Open [trial.html](../../demo/trial.html) locally. Choose the next Engineering check using source records for three tickets and a prepared note for three more. The page reports your accuracy and review times. The comparison excludes model generation. A precomputed note can reduce reading time even when waiting for the model would erase that gain. Practice, the small sample and familiarity with the cases can affect the outcome. No participant data was used in the automated benchmark.
