# Independent QA results

The [recorded demonstration](Live.md) and this campaign used separate runs. The independent campaign found no contradiction with a supplied expectation. **Overall verification remains incomplete.** The counts below describe fields and consistency comparisons, not distinct customer cases.

## Original blind campaign

The runner captured the results before opening the independent answer file. It used synthetic data, real CLI and MCP readers where gathering was possible, and scripted agent turns for the offline cases. In live investigations, OpenClaw ran inside NVIDIA OpenShell and reached the local model on the Windows host through a private relay.

| Mode | Attempts | Matched checks | Failed checks | Unverified checks |
| --- | ---: | ---: | ---: | ---: |
| Offline | 144 | 18,986 | 0 | 289 |
| Live | 20 | 4,628 | 0 | 80 |

For each of six cases the structured findings, timeline and ordered handoff agreed across three rounds. The cases covered baseline, provider outage, earlier cutoff, incomplete receipt coverage, a matching receipt and a newly rotated ID. The last two investigations restricted and restored the provider read grant. All six OpenShell controls passed. There were no missing or blocked attempts.

One cold CLI run took 33.295 seconds. The median of 19 warm runs was 34.359 seconds. Model wait was included. Sandbox setup was excluded. Other tests ran concurrently. No human time savings were measured.

## Why the score stays open

- 252 comparisons had no expected reason code.
- 93 variants had no independent business projection, including restricted and restored access. The separate permission checks still applied.
- 18 live records lacked direct evidence of the internal attempt ID.
- Six lines from four extra cases fell outside the deterministic wording rules.

The QA-only observer was then corrected to capture an ID from a committed, successful internal lookup. Six new live runs and six new offline runs all matched that field. The targeted retest had 3,513 matching checks, 40 missing expected reasons and zero failed comparisons. It did not replace or extend the original 20-run series.

## Reproduction boundary

Use the [judge walkthrough](../setup/README.md) to exercise the main workflow and [OpenShell probes](../../openshell/README.md). The test suite includes synthetic controls for the independent grader. The external answer file, raw host logs and private VM helper are excluded. The published material supports repeating the demonstration and tests, not regenerating the historical blind grade from scratch.
