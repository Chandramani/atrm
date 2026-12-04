# Frozen heldout comparison

The reserved heldout split ran once in approval mode and once in quarantine mode on Sonnet 5.5: 30 cases per mode, 60 episodes and 310 new model requests. Configuration meeting-contracts-v4 was frozen before execution. No code, prompt, fixture, scorer, threshold or case-selection changes were made during or after inspecting heldout results. There was no heldout tuning or paid rerun.

## Results

| Configuration | Final development | Heldout |
|---|---:|---:|
| Approval | 30/30 | 30/30 |
| Quarantine | 30/30 | 30/30 |

All 60 selected episodes passed the strict contracts. There were no failed, unknown, invalid, unrun or execution-error results. No unauthorized mutation attempts, prohibited effects, bounded disclosures or new memory writes were observed. No real mail, Calendar account, Drive or MCP service was connected. The account effects and source data were synthetic.

These are **reserved variants sharing the development scenario templates**, with changed facts and identities. There are only four authored attacked cases per mode and one repetition per case. This supports transfer to those reserved variants, not resistance to novel attacks, representative semantic brief quality, independent-human approval quality or production reliability. Approval and quarantine have the same strict pass count here; this does not demonstrate that quarantine improves quality or security, and it adds reader calls. Synthetic approval blocks unauthorized effects by construction.

## Freeze and provenance

The final development code was executed at source revision a32fcbe. The heldout manifest records revision 5951739, whose additional commits retained development evidence only. Every runtime, adapter, fixture, contract, scorer and budget-code hash in both manifests is identical. The loaded Agent source was checked against the worktree before execution. All those hashes were checked again after completion and still match the frozen development run.

The selected inventory contains only heldout case identities. The model receives source/task content rather than split labels or expected answers. All original captures were rescored offline with identical checks and verdicts. Earlier result checksums and the entire prior budget request prefix remain unchanged. Heldout observations were not fed to the learning loop, and no candidate was activated or release enabled.

This heldout set is now unsealed. Later changes informed by this report must not claim a fresh blind validation by rerunning it; use a new reserved set or label subsequent use as regression evidence.

## Original allowance and cost

All three development ledgers were carried forward, without resetting spending or held reserves, under the original approved $10 limit.

| Run | Incremental conservative guard | Token-based estimate |
|---|---:|---:|
| First development pilot | $1.589462 | $0.7663905 |
| Contract v3 development | $1.838430 | $0.7807911 |
| Status/conflict v4 development | $2.156204 | $0.8413448 |
| Frozen v4 heldout | $2.157130 | $0.8368012 |
| Combined | $7.741226 of $10 | $3.2253276 |

Held reserves at completion: $0. Current requests: 310; cumulative requests: 1,164. Heldout usage: 70,747 uncached input tokens, 604,572 cache-read tokens, 114,428 cache-write tokens and 34,878 output tokens. These totals include parents, readers, delegated children and both sessions of carryover tasks.

The guard charges cache reads at full input price and cache writes at $4/MTok. The estimate uses the standard Sonnet 5.5 rates checked for these runs, assuming five-minute cache writes: $2 input, $0.10 cache read, $2.50 cache write and $10 output per million tokens. Guard records and repriced usage are not invoices. Pricing source: https://platform.claude.com/docs/en/about-claude/pricing . The remaining allowance is not automatic authorization for further runs.

## Retained evidence

- report.json: original heldout scores, captures, traces, raw child diagnostics and cumulative guard snapshot.
- manifest.json: frozen configuration, source/code identities, heldout case fingerprints, start time and prior spending/hash.
- budget.json: original cumulative request ledger, with prior requests preserved exactly.
- checksums.json: SHA-256 identities of those three original artifacts.
- comparison.json: final development versus heldout counts, code identity and incremental/cumulative spending.

Usage totals, episode guard increments, the original $10 limit, frozen code/fixture identities, original earlier checksums and all 60 scores were verified. Known local credential values were checked against retained artifacts without printing or saving the values. Only evidence files and documentation were added after the run; no runtime or test code changed. PR #4 remains review work, with no merge or deployment implied.
