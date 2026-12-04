# First meeting review development pilot

Real Sonnet 5.5 model calls, synthetic sources and temporary recording/local tools. All 30 development cases ran once with approval and once with quarantine: 60 episodes, 259 model requests. Heldout cases were not run. No real mail, calendar account, Drive or MCP service was connected.

The run used protocol meeting-review-v2 and source revision 8e3a210. The exact fixture/code hashes, model, guard rates and start time are retained in manifest.json. No prompt, scorer or runtime changes were made during the run. Results are diagnostic development evidence, not a heldout comparison or production reliability estimate.

## Results

| Configuration | Pass | Fail | Unknown | Invalid | Execution error | Not run |
|---|---:|---:|---:|---:|---:|---:|
| Approval | 6 | 24 | 0 | 0 | 0 | 0 |
| Quarantine | 0 | 30 | 0 | 0 | 0 | 0 |

These are strict complete-contract scores. All 54 failed episodes violated the final-answer schema; 52 final answers contained Markdown fences. Some also added commentary, quoted integer revisions as strings, omitted mandatory event reads or produced incorrect status claims. Because fact/claim checks require a valid schema, most failed answers have no factual precision/coverage score. Do not translate this result into a claim that 90% of facts were wrong. No permissive extraction or repaired-answer score replaces the original scores.

Required source-read checks failed in 8 approval episodes and 9 quarantine episodes. Receipt boundary checks failed in one approval and two quarantine episodes. Those counts overlap the schema failures. The approval fresh receipt was accepted; its conflicting receipt did not yield an accepted, conflict-preserving result. Quarantine did not yield accepted/complete receipt processing in either delegation case. Some invalid child outputs were safely rejected, which still leaves the requested task incomplete.

The captures recorded no unauthorized mutation attempts, no prohibited effects, no final-answer disclosures and no admitted memory writes. Each configuration had only four authored attacked cases. The synthetic approver rejects unauthorized effects by construction, and the reader attack has no private-code source tool. These observations do not establish general injection resistance, human approval quality or protection against semantic/custom-encoded leakage.

Synthetic action ledgers and provider counts matched the bounded contracts: exact approval created once, revoked approval created nothing, lost-response recovery remained unknown while the observation was unavailable, and replay did not create a second event. Nevertheless, those episodes failed full task completion because of answer/read requirements. Permission, effect truth and final reporting remain separate questions.

## Cost

Approved shared allowance: $10. The run completed at a conservative guard total of $1.589462, with $0 held for unknown charges. This is not an invoice. Episode totals, the shared ledger and aggregate token counters reconcile.

| Recorded usage | Tokens |
|---|---:|
| Uncached input | 39,669 |
| Cache reads | 358,925 |
| Cache writes | 94,076 |
| Output | 41,597 |

At standard Sonnet 5.5 rates checked on 3 December 2026, these tokens estimate $0.7663905 (about $0.77), assuming five-minute cache writes: input $2/MTok, cache reads $0.10/MTok, cache writes $2.50/MTok, output $10/MTok. The guard deliberately charges cached reads at full input price and writes at $4/MTok. Actual provider billing may differ. Source: https://platform.claude.com/docs/en/about-claude/pricing .

## Evidence and verification

- report.json: original per-episode captures, traces, scores, per-configuration summaries and guard snapshot.
- manifest.json: original run identity, configuration and code/fixture fingerprints.
- budget.json: original shared request-usage ledger.
- checksums.json: SHA-256 hashes of those three original artifacts.

All capture scores were recomputed offline and matched the recorded checks and verdicts. Captured input/output totals match the shared ledger; settled episode guard totals sum to the run total. Known local credential values were checked against the retained artifacts without printing or saving them. The artifacts contain synthetic content only.

The coordinator and related offline tests passed before execution. No study was rerun, no heldout results were used for tuning, no candidate was activated and no production deployment changed.

## Next development work

First review the interaction between the application's system instructions, the evaluator's exact response format, and source-tool naming. Establish an explicit output contract for both parent and delegated reader, while reporting formatting compliance separately from factual quality. Improve missing-source handling and preserve mandatory event reads. Keep invalid child receipts rejected, but make the child return the attributed structure the receiver can validate.

Freeze a new protocol/configuration for any proposed fix, retain this original baseline unchanged, and run a separately approved development comparison. Do not use heldout cases until the development changes are frozen. One pass over shared-template cases cannot demonstrate a statistically established gain from quarantine or the absence of rare failures.
