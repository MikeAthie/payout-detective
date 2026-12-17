# What Support sees

These examples use synthetic payouts. The integration harness scripted both agent turns and exercised the CLI, MCP transport, Python readers, decisions, validation and renderer. The only omitted line from each full report contains the per-run ID and revision metadata. These examples illustrate behavior and do not establish live model or OpenShell results.

## A · A return after the dashboard update

The log contains a completion update. It arrived two days before the provider recorded the return. No matching return receipt appears in the covered interval. The next checks belong to two teams.

```text
Synthetic payout po_1042  |  As of 2026-12-16 10:00:00 UTC
Stages  |  gathering complete  |  explanation accepted

Findings
The internal view shows completed. [L1]
The provider recorded a return. [P3]
The internal status conflicts with the provider return. [P3, L1]
No matching return receipt appears in the covered window. [P3, WQ1]
Beneficiary credit remains unverified.
Merchant re-credit remains unverified.

Timeline
2026-12-14 10:00:00 UTC  Provider recorded dispatch. [P1]
2026-12-14 10:00:02 UTC  Ingress logged a completion update. [W1]
2026-12-14 10:00:03 UTC  Internal view showed completed. [L1]
2026-12-16 08:30:00 UTC  Provider recorded failure. [P2]
2026-12-16 09:00:00 UTC  Provider recorded a return. [P3]
Receipt log, complete search from 2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC. [WQ1]

Possible explanation
A missed update could explain the discrepancy. The cause is unknown.

Keep the ticket open (R03)
Next checks for Payments Operations with Engineering
1. Payments Operations - Verify the return. [P3]
2. Payments Operations - Verify merchant re-credit. No supporting record is in scope.
3. Engineering - Compare delivery attempts with ingress. [P3, WQ1]
Do not resend the payout or promise a refund.

Reader calls
get_payout po_1042 [LQ1, L1]
get_provider_history pid_7K2M [PQ1, P1, P2, P3]
find_webhook_receipts pid_7K2M [WQ1, W1]
```

## F · A different provider identifier

The request stays `po_1042`. The scripted client used the ID returned by the first handler and exercised the other valid read order. These are the final three lines of the report. The financial findings and R03 handoff match A.

```text
get_payout po_1042 [LQ1, L1]
find_webhook_receipts pid_e15664869e0546ce9a95e61576bea94f [WQ1, W1]
get_provider_history pid_e15664869e0546ce9a95e61576bea94f [PQ1, P1, P2, P3]
```

## B · Remove provider history

The provider reader succeeded with an explicit unavailable response. The remaining data is insufficient to establish a return or a missing return receipt. The investigation still completes.

```text
Synthetic payout po_1042  |  As of 2026-12-16 10:00:00 UTC
Stages  |  gathering complete  |  explanation accepted

Findings
The internal view shows completed. [L1]
Provider outcome is unverified. The provider was unavailable. [U1]
A status mismatch is unproven. [U1, L1]
Receipt status remains unverified. [U1, WQ1]
Beneficiary credit remains unverified.
Merchant re-credit remains unverified.

Timeline
2026-12-14 10:00:02 UTC  Ingress logged a completion update. [W1]
2026-12-14 10:00:03 UTC  Internal view showed completed. [L1]
Receipt log, complete search from 2026-12-14 10:00:00 UTC through 2026-12-16 10:00:00 UTC. [WQ1]

Keep the ticket open (R04)
Next checks for Payments Operations
1. Payments Operations - Recheck the provider. [U1]
Do not resend the payout or promise a refund.

Reader calls
get_payout po_1042 [LQ1, L1]
get_provider_history pid_7K2M [U1]
find_webhook_receipts pid_7K2M [WQ1, W1]
```

## Reproduce the checks

After [setup](../setup/README.md), run the following from the repository root.

```sh
uv run --offline --no-sync python -m pytest -q tests/integration/test_investigation.py tests/integration/test_stdio.py
```

For real OpenClaw and OpenShell results, see the [five live investigations](Live.md).
