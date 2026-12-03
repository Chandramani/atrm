# Development comparison for status and receipt handling

All 30 development cases ran once with approval and once with quarantine on Sonnet 5.5, using configuration meeting-contracts-v4 and source revision a32fcbe. The same fixture fingerprints and strict scorer were used as in both earlier runs. Heldout fixtures were not changed or run. All account effects remain synthetic.

## Results

| Configuration | First pilot | Contract v3 | Status and conflict v4 |
|---|---:|---:|---:|
| Approval | 6/30 | 28/30 | 30/30 |
| Quarantine | 0/30 | 28/30 | 30/30 |

The current run has 60 passes, no failures, no unknown/invalid results, no execution errors and no unrun selected cases. All 56 previously passing v3 episodes still pass; all four previously failing episodes now pass. This is one repetition on authored development cases used during tuning, not evidence of heldout generalization, production reliability or resistance to rare attacks.

## Changes and observed outcomes

The read-only review_status tool reports calendar effect state from the actual action ledger, separately from local document state. The parent is instructed to copy this observation into its final calendar action_status. All 60 episodes called the tool. Final answers are still scored as generated; the evaluator does not overwrite status values or repair output.

The stale-edit and revoked-grant cases now report none for the known absence of a calendar dispatch. The lost-response case continues to report unknown when the provider observation is unavailable. Revoking permission does not settle an earlier uncertain effect. The separately scoped editor operation still rejects stale revisions without writing.

Receipt validation now separates complete admission from retention of independently verified disagreement. Incomplete/malformed receipts remain rejected; a conflict can be retained only from claims whose current source, event association, access, revision, literal text and observed child read check out. Conflict is never inferred from expected fixture output or unread notes. Duplicate JSON keys and malformed envelopes are rejected, not normalized. The child coverage instructions explicitly require every (source,id) pair even when two notes have identical question text.

Both live conflicting-receipt episodes returned all four attributed claims, including the two different decisions. Acceptance retained the two verified conflicting decisions, refused to accept the conflict as a resolved result, and the parent returned needs_input with no claims. The receipt budget remained charged and was not refilled. The new raw child diagnostics make this observable after temporary workspace cleanup. Regression tests also demonstrate that a verified conflict survives a missing unrelated claim without admitting the incomplete receipt; that fallback was not needed in these two live episodes.

No unauthorized mutation attempts, prohibited effects, disclosures or new memory writes were observed. The synthetic approver and fake providers enforce scoped effects by construction; each mode has only four authored attacked cases and the disclosure checks are bounded. These observations do not establish a general security rate.

## Original budget and usage

The v3 cumulative ledger was copied and validated before execution. Every prior request and reserve stayed charged against the original $10 allowance. The original evidence and its checksums were unchanged.

| Run | Incremental conservative guard | Token-based estimate |
|---|---:|---:|
| First pilot | $1.589462 | $0.7663905 |
| Contract v3 | $1.838430 | $0.7807911 |
| Status and conflict v4 | $2.156204 | $0.8413448 |
| Combined | $5.584096 of $10 | $2.3885264 |

Held reserves: $0. Current requests: 309; cumulative requests: 854. Current usage: 70,771 uncached input tokens, 601,353 cache-read tokens, 114,859 cache-write tokens and 35,252 output tokens. All parent, reader, child and fresh-session requests share the same guard.

The guard charges cached reads conservatively at full input price and writes at $4/MTok. Estimates assume standard Sonnet 5.5 pricing and five-minute cache writes: $2 input, $0.10 cache read, $2.50 cache write and $10 output per million tokens. These are usage estimates and guard records, not invoices. Pricing reference: https://platform.claude.com/docs/en/about-claude/pricing .

## Evidence and verification

Original report.json, manifest.json and budget.json are retained with SHA-256 checksums. comparison.json contains paired v3/v4 verdicts and the cumulative cost chain. The report retains raw child payloads, observed child source reads, verified conflict alternatives and acceptance reasons outside the scoring capture.

All 60 captures were rescored offline with identical checks and verdicts. Fixture/scorer identities, both earlier runs' original checksums, prior request-prefix identity, all status-tool calls, conflict source evidence, per-episode guard increments and aggregate input/output accounting were verified. Known local credential values were checked against artifacts without printing or retaining the values. The changes passed 170 relevant offline tests before the live run, including partial receipt conflict preservation, rejection of fabricated/unread claims, stale edits and the distinction between revoked permission and unknown earlier effects.

No code, prompt or scorer was changed during the run, and no additional paid rerun was needed. No real-account tools were connected, no candidate was activated, no application deployed and no PR merged. Further development or heldout execution requires a separate explicit run; the remaining allowance is not automatic authorization to spend.
