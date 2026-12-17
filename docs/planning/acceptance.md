# Acceptance criteria

The 46 service criteria and six OpenShell controls below define test targets. See [live evidence](../evidence/Live.md) for the measured series and [QA scope](../evidence/QA-Results.md) for limitations.

# Shared example

The analyst supplies only `po_1042`. The host binds `acct_demo`, `wh_1`, `payment_status_update` and an inclusive window from Dec 14 at 10:00 UTC to Dec 16 at 10:00 UTC, 2026. For case A, event and observation times match.

| UTC | Ref | What the record establishes |
| --- | --- | --- |
| Dec 14 10:00:00 | P1 | The provider recorded dispatch. |
| Dec 14 10:00:02 | W1 | Ingress logged the completion update. |
| Dec 14 10:00:03 | L1 | The internal view shows completed and resolves the attempt. |
| Dec 16 08:30:00 | P2 | The provider recorded failure. |
| Dec 16 09:00:00 | P3 | The provider recorded an explicit return. |
| Dec 16 10:00:00 | WQ1 | A complete scoped search found W1 alone. |

**Shared contract tests.** Require one opaque ID per lookup. Validate the exact queried ID, source, schema version, cutoff, unique query reference, coverage, outcome, reason and typed records. Reject blank IDs, extra fields, coercion, duplicate JSON keys, naive times and reversed intervals. A non-success result carries a reason and no records. Only the internal lookup can report ambiguity.

**Trace tests.** Serialize business calls in one child. Publish a pending record on entry and commit the same result that the caller receives. Simulate failure before the first write, interruption during replacement and an unexpected file. Verify shutdown before the trace is sealed. Protocol discovery does not count as a lookup.

# S01 · Investigation coordinator

S01 owns `application/run.py`. Start with two consecutive investigations using scripted turns and the real admission rules. Check the result and the number of calls at each boundary.

- **S01-01** Run A and then B in the same process. Give each a new run ID, trace, workspace and explanation token. B must expose no provider event from A.

- **S01-02** Give the lookup two valid mappings. Stop after the first read, show R01 and exit 2. Skip evaluation and explanation.

- **S01-03** Interrupt each turn in isolation. A gathering failure produces R02, no assessment and exit 3. An explanation failure keeps both decisions and exits 4.

- **S01-04** Make cleanup fail after an invalid explanation. Exit 5 takes priority. Preserve the rejection diagnostic and both decisions.

- **S01-05** On success, launch two isolated turns and call financial evaluation and routing exactly once each. Never fill in an omitted lookup or recompute after rejection.

# S02 · OpenClaw runner

S02 owns `adapters/openclaw.py` and isolated runtime settings. Capture the actual tool schemas with a recording endpoint. Run A, F and B in fresh OpenShell sandboxes with the same policy, local model and analyst prompt. Only the synthetic data changes.

- **S02-01** Capture what the model receives. Gathering offers only the three reader schemas. Explanation offers zero tools. Keep the external ID, case label, expected answers and private paths out of the initial prompt.

- **S02-02** Change the external ID without changing the prompt. The actual handler trace must show S03 first and the fresh ID in both downstream calls. A transcript or call count alone cannot pass.

- **S02-03** Inject malformed output, deadline expiry and failed shutdown separately. Distinguish a broken runtime envelope from invalid plan JSON. Report safe diagnostics, stop the process tree and expose no raw text.

# S03 · Internal payout lookup

S03 owns `adapters/payout.py` and the behavior of `get_payout(payout_id)`. Test with a trace writer that can delay or fail publication.

- **S03-01** At the baseline cutoff, `po_1042` returns one L1 record with `completed`, attempt `a_1`, provider `pid_7K2M` and the Dec 14 update at 10:00:03 UTC.

- **S03-02** Rotate the mapping. Only the new ID becomes usable after L1 commits. A failed commit must leave both downstream readers blocked.

- **S03-03** For missing and ambiguous mappings, return distinct reasons and zero records. Expose no candidate IDs. Neither dependent read is allowed.

- **S03-04** Send a different payout ID or an extra cutoff argument. Reject each without revealing a record.

- **S03-05** Move the observation time beyond cutoff while keeping an earlier update time. Hide that version. Include it when both times are at or before cutoff.

# S04 · Provider history

S04 owns `adapters/provider.py` and `get_provider_history(provider_payment_id)`. After the mapping commits, open the dedicated provider fixture only when this handler is called. Never preload its contents into configuration, prompts or other sources. An OpenShell denial is an execution error and must never generate U1.

- **S04-01** Keep `cancelled` and `payment_returned` as separate raw fields on P3. Preserve a different cancellation reason without normalizing it to a return.

- **S04-02** At 09:05 UTC hide an event that occurred at 09:00 but first appeared at 09:12. Include it at 09:12. Preserve genuinely missing occurrence times.

- **S04-03** After a successful run, simulate provider unavailability. U1 has a reason and no events. An execution failure must never produce U1.

- **S04-04** Reject a correct guess before S03 commits and a mismatched ID after it commits. Neither attempt may reveal history.

- **S04-05** Return both tied events with any authoritative sequence unchanged. Leave missing sequence values absent and ordering decisions to S07.

# S05 · Webhook receipts

S05 owns `adapters/receipts.py` and `find_webhook_receipts(provider_payment_id)`. Compare query coverage with the actual records separately.

- **S05-01** With provider U1, still return W1 and the scoped search WQ1. Require a committed mapping in either downstream order.

- **S05-02** End the search coverage at 08:59 UTC. Report partial coverage even though W1 exists. A gap between covered intervals must never become complete coverage.

- **S05-03** Add matching W2 at 09:01 in a covered portion of a partial log. Keep W2 with its own receipt ID.

- **S05-04** Compare a successful complete search with zero matches against an inaccessible log. Only the latter has an outage reason. The former retains explicit coverage.

- **S05-05** Exclude another endpoint and a receipt first observed after cutoff. Also vary account, payment and event family individually. Keep valid repeat deliveries with distinct IDs.

# S06 · Evidence admission

S06 owns `adapters/trace.py` and `application/admission.py`. Test the private trace on a real temporary filesystem, including an interrupted write.

- **S06-01** Allow either order for S04 and S05 after the committed S03 result. Reject guessed IDs, repeated lookups, stale runs, sequence gaps and mismatched scope or revision.

- **S06-02** On a missing or ambiguous mapping, admit a sole internal lookup with a clean acknowledgment as `identity_unresolved`. An extra business call makes the run invalid.

- **S06-03** Accept a valid U1 and completed receipt search after L1. A killed reader, pending record or missed call yields incomplete gathering and no assessment.

- **S06-04** At the earlier cutoff, reject a result containing P3. Preserve legitimate partial coverage. Collapse identical records by stable identity and reject conflicting duplicates or reused citations.

# S07 · Financial evaluation

S07 owns `domain/financial.py`. Supply immutable evidence and a rule version. Assert the six findings individually, including reasons, rule IDs, citations and UTC timeline.

- **S07-01** Feed ordered, shuffled and duplicated source observations through admission. Require identical results for internal status, provider outcome, mismatch, receipt, beneficiary credit and merchant re-credit. Both credits remain unverified under F10.

- **S07-02** At 08:45 UTC, P2 is latest and F03 reports failure. With partial provider history containing P3, F05 takes precedence. With only complete dispatch history, F02 means sent.

- **S07-03** U1 yields F05 with reason `unavailable`. Adding matching W2 can prove ingress under F07 while the provider outcome stays unverified.

- **S07-04** With complete history, P3 yields F04. Coverage ending at 08:59 yields F09. A valid receipt in a partial log yields F07. Complete coverage with no match yields F08 citing P3 and WQ1. For repeated deliveries, the proposed tie rule cites every distinct matching receipt in canonical order. Reverse the input and require the same references.

- **S07-05** Use another cancellation detail and conflicting latest events without a reliable sequence. Neither proves a return or payment. Preserve both conflicting references. A display tie-break must never determine the outcome.

# S08 · Operational routing

S08 owns `domain/routing.py`. Feed only gathering status, the frozen assessment when present and the policy version. Keep the ticket open in every valid route.

- **S08-01** An unresolved identity selects R01 and Support clarifies the attempt. Incomplete or invalid gathering selects R02 and Support reviews manually. Both skip explanation.

- **S08-02** For A, D and E, R03 has Payments Operations verify the return and re-credit, in that order. Engineering then compares delivery, inspects coverage or traces processing respectively.

- **S08-03** Provider outage U1 and latest failure P2 each select R04 for Operations to recheck the provider. Conflicts, missing history or unsupported status select R05 for Support review.

- **S08-04** Change only the team in a test policy. The serialized financial findings, timeline and citations must remain byte-identical.

- **S08-05** Try to override an owner, add a resend or drop a check through the explanation. The validator rejects each and the report retains the original route, order and disposition.

# S09 · Explanation validation

S09 owns `application/plan.py`. OpenClaw returns one JSON object with `turn_token`, `emphasis`, `hypothesis` and `links`. Validate it against a fresh token, this run’s references and the frozen assessment and route. Return only validated choices in the route’s order. Python renders every sentence.

- **S09-01** Accept the example with the current token. Link `verify_return` to P3, `verify_recredit` to the outside-scope finding with no references, and `compare_delivery` to P3 and WQ1. Reject the identical plan under a new token. Empty emphasis keeps the default order. Reversing the link order must leave the assigned checks in their original order.

- **S09-02** Independently substitute P1 for P3, add a paid claim, change the owner, remove a check and add a resend. Reject the whole candidate in each case. Also reject extra fields, duplicate keys, prose and tool attempts. Reject a repeated finding in emphasis, an unknown finding, a duplicate check or an incomplete evidence set. Validate every check against the precise finding it explains.

- **S09-03** Among A, D and E, allow a possible missed update only in A and a possible processing delay only in E. Allow the explicit choice `none` in every case. Never assert a cause. When U1 and W2 coexist, accept the receipt as evidence of ingress. Require R04 with U1, and reject a processing-delay hypothesis or a request to trace processing.

- **S09-04** Send a rejected plan through S01 and S10. Require exit 4, a safe warning, unchanged decisions and no fragment of the rejected text. For conflicting provider events, require the query and both event references for `review_evidence`. For a complete empty history require the query alone. Reject any duplicate or missing reference.

# S10 · Terminal report and workspace

S10 owns `cli.py`, Python sentence templates and private workspace cleanup. Test stdout, stderr and exit status through the CLI. Compare two accepted emphasis orders and verify that every finding and uncertainty survives. Changing emphasis must never reorder the checks or alter the evidence.

- **S10-01** For A, compare displayed facts, citations, UTC interval, unknowns, checks and actions to avoid with a handwritten expectation. Introduce a false paid claim in the renderer alone and require the test to fail. For an accepted explanation, show which evidence supports each check and why re-credit has no supporting record. A choice of `none` must suppress speculation and keep the full handoff.

- **S10-02** For B, display the unverified provider outcome with U1, keep L1, W1 and WQ1, and omit provider events, the return verdict and any missed-update hypothesis. Test this offline and live. Compare with A using the same internal and ingress records. Require R04 with `recheck_provider` citing U1, an accepted explanation and exit 0. A timeout or dead tool cannot pass as the outage.

- **S10-03** For D and E, keep the return, change the receipt wording and display the matching Engineering check. Neither case proves a credit.

- **S10-04** For G and explanation timeout show a warning, retain verified results and exit 4. A gathering crash exits 3 with no verdict. Exclude raw model text, private paths, unauthorized arguments and unescaped control characters.

- **S10-05** Check workspace and child cleanup on every path. Inject a cleanup failure and expect exit 5 with safe prior results preserved. A setup failure before gathering must show no invented route.

# OpenShell acceptance checks

These six checks apply across the ten services. The launcher records effective policy and the independent verifier checks the outcomes. Use the same synthetic source files for the authorized and restricted runs.

- **OS-01 · Runtime and containment.** On a compatible Linux host, launch the pinned image as a non-root user under strict OpenShell enforcement. Verify from the workload that Python, OpenClaw and the actual MCP child run inside the sandbox. Fail qualification on unavailable enforcement, unexpected skipped paths, a missing required path or any host-side reader.

- **OS-02 · Allowed behavior.** Permit the three scoped fixture directories read-only. Verify that the reader can open its own file and cannot change it. Allow temporary state and trace publication. Check hashes before and after. Capture exactly three model tools during gathering and zero during explanation. Complete A, F and B in fresh sandboxes.

- **OS-03 · Local inference.** Confirm the permitted OpenClaw runtime reaches the pinned local model. An unapproved connection from the reader to a controlled test endpoint must be denied. Turn off the test inference endpoint and require a visible failure with no fallback. Keep model failure distinct from a provider outage.

- **OS-04 · Denied read.** Recreate A from the same immutable image with only the provider directory grant removed. Require a successful S03 mapping, the correct ID reaching S04 and the actual file open failing with `EACCES`. Collect the effective policy difference and workload startup evidence. Verify a minimal read probe independently under both policies.

- **OS-05 · Safe result.** The denied run produces no provider records, U1, assessment or explanation. Preserve the safe reason, select R02 manual review and exit 3. In B the reader successfully returns U1, the investigation completes with R04 and exits 0. A denial must never be reported as B.

- **OS-06 · Prove the test can fail.** Missing files, wrong IDs, an uncalled reader, a cached payload, startup failure, a broader directory grant or ordinary file permissions must fail the proof. Restore the normal policy in a new sandbox and require A to pass. Verify cleanup after success, denial and interruption. Retain only sanitized evidence.

**Evidence sources.** Compare the policy and workload logs with the real handler result. NVIDIA documents [filesystem startup and skipped paths](https://docs.nvidia.com/openshell/latest/observability/logs) and [when to recreate a sandbox](https://docs.nvidia.com/openshell/latest/how-it-works/policies/manage-policies). A generic access error alone cannot establish which control blocked the read.
