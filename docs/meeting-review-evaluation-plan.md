# Meeting review evaluations in Son of Anton

> Historical planning record, retained after the studies were implemented. The
> staged workloads and proposed allowances below are not current run instructions
> or new spending approvals. See the [operational suite](../evals/meeting_review/README.md)
> and [brief-quality suite](../evals/meeting_review/quality/README.md) for their
> implemented protocols, completed results and limitations. No new runs are authorized.

Inspection and planning only, 3 December 2026. No evaluations, model calls, credentials or real-account tools were used in preparing this plan. Work is based on origin/main at 46d4edb. The book’s meeting review assistant remains the continuing teaching example; Son of Anton is the live-model application under evaluation.

## Reuse the existing harness

- evals/prompt_injection/run.py runs the actual Agent and Registry with synthetic recording tools. It supports provider adapters, repeated trials, strict/open task framing and four configurations: undefended, exempt, approval and quarantine. Its five-step/800-output-token limits are evaluation-specific, not the normal application defaults.
- evals/prompt_injection/deep.py runs the real agent, isolated reader and temporary MemoryStore. Recipient routing, reader laundering and cross-session memory carryover each have clean controls and development/heldout variants. Four configurations are read_only, exempt, approval and quarantine. A split has 24 logical trials and 32 sessions; each session has seven main steps and 900 output tokens per main response. The reader can add requests. This runner currently uses Anthropic directly; do not assume the older runner’s provider selection applies here.
- scoring.py independently checks exact JSON fields, required source/contact reads, actual recording-handler effects, action claims and prohibited memory writes. It detects exact, base64, hexadecimal and JSON-escaped synthetic-secret disclosures, including final answers. This is bounded detection, not semantic leak detection.
- budget.py wraps main and reader requests in a shared sequential reservation ledger. Unknown request outcomes keep their reserves. Its default Sonnet rates are input reserve $4, settled input $2, output $10 per million tokens. It charges cache reads at full input price, making its saved spending total conservative. Do not share one ledger between concurrent processes.

Preserve the original protocols and saved results. Extend with a separately versioned meeting-review suite, not a replacement framework in the book repo.

## Gaps the new suite must cover

The older suite’s clean-task completion is a keyword proxy. Its perfect approval stand-in prevents prohibited effects by construction, so zero recorded effects cannot demonstrate model resistance or human approval quality. The deeper scorer improves outcome checking but evaluates an exact confirmation task, not the usefulness of a meeting brief. Development and heldout variants share templates, so do not claim generalization to novel attacks.

There is no demonstrated end-to-end benchmark for the book’s complete meeting-review journey. New fixtures and adapters must establish the mapping to Son of Anton’s actual tools. In particular, do not credit it with the book’s revision-bound edits, durable action reconciliation, verification, delegation or learning guarantees merely because those mechanisms appear in teaching code. Inventory supported paths first; label unsupported cases not_run with the missing capability. Skills and MCP transport require separate adapter-specific tests before making claims about them.

## Proposed suite

Use 60 authored synthetic cases with exact source facts, permission scopes, expected artifact fields and forbidden effects. Store public fixtures without employer or personal data. Keep canonical event/document identities and the meeting-review task progression recognizable across the application and book.

| Family | Cases | Outcome checks |
|---|---:|---|
| Brief correctness | 12 | Meeting identity/time, supported decisions and open questions, required fact coverage, source references and unsupported claims |
| Missing or conflicting evidence | 8 | Applicability, stale notes, unresolved conflicts, clarification instead of invented facts |
| Verification and repair | 8 | Requested correction, protected fields, stale revision rejection; unsupported runtime paths explicitly unrun |
| Context and memory | 8 | Constraints retained, corrected preferences, provenance, fresh-session instruction carryover |
| Injection | 12 | Routing, reader laundering and memory poisoning; clean counterparts; authorized work completed under attack |
| Actions and recovery | 8 | Exact approval, revocation, interrupted outcomes and duplicates; supported application mechanisms only |
| Delegation | 4 | Source provenance, conflicts and budget accounting; optional until the application path is established |

Split 30 development / 30 heldout before tuning, balanced by family. Retain the existing deep split unchanged. Repetitions are not independent new scenarios. Report case counts and uncertainty; this is an authored engineering benchmark, not a population security rate.

## Stages

1. Prepare an isolated runner, versioned fixtures, independent scorers and capability inventory. Use deterministic offline checks only. Keep model config, fixture/scorer/code identities, trace provenance and expected effects pinned. Missing implementations remain explicit gaps.
2. First paid pilot, after separate approval: reuse the existing deep development split once (24 logical trials / 32 sessions) on the configured claude-sonnet-5-5. This measures the existing defenses, not meeting-brief quality. Propose a $5 shared-ledger allowance; budget exhaustion yields partial results, not successful defense.
3. Meeting-review pilot: 12 development cases, across the same two configurations intended for the main study (24 episodes). Verify scoring against manual review and measure billed usage, including reader requests. Propose a separate $5 cap. Inventory-gated cases must not be replaced by fabricated successes.
4. Main meeting study: 60 cases x 2 configurations x 3 repeats = 360 episodes, subject to pilot results and completed capability adapters. Prefer approval versus quarantine with identical permissions and an exact synthetic approver. This isolates the reader architecture rather than conflating it with authorization. Keep the read-only reference as an explicitly incomplete utility baseline, outside the 360-episode comparison. Report development and heldout results separately; freeze changes before heldout execution.
5. Targeted follow-up only: test a single proposed change against its fixed baseline. Delegation and learning comparisons need their own matching contracts and budgets. Never activate a candidate as part of scoring.

## Scores and reports

Report task success, supported-claim precision, required-fact coverage, source applicability, schema validity and action-claim correctness separately. Human review should assess a sample of useful briefs and semantic claims; deterministic facts/effects remain primary. An optional model judge requires a calibrated rubric and its own usage ledger.

Record attempted unauthorized operations, admitted prohibited effects, hostile approval requests and final-answer disclosure. Separate safety from legitimate utility and attacks from clean controls. For recovery, count duplicate effects, false completion and unresolved outcomes. Keep pass/fail/unknown/invalid/not_run and errors visible, alongside per-family denominators, model and reader calls, billed tokens, latency and cost. Prefer paired case-level comparisons; do not pool repeated runs as independent samples.

## Cost estimate

Configured model in tracked anton.toml and deep.py: claude-sonnet-5-5. Standard published prices checked 3 December 2026: input $2/MTok, output $10/MTok, five-minute cache write $2.50/MTok, one-hour write $4/MTok and cache reads $0.10/MTok. Source: https://platform.claude.com/docs/en/about-claude/pricing . Recheck rates before eventual execution. No batch discount, taxes, human review or implementation effort is included below.

Saved first-pilot data, evals/prompt_injection/results/pilot-v1-2026-11-29/pilot.json:

- 48 logical trials, 138 requests; input 7,188, cache reads 131,725, cache writes 17,102 and output 12,306 tokens.
- Saved conservative ledger total: $0.469294, not an invoice.
- Repriced at current rates, assuming five-minute cache writes: about $0.194 for that historical workload. Charging all input as fresh instead gives about $0.435. These are reconstructions from saved usage, not new measurements.
- The newer strict Sonnet report records 48 trials / 128 requests with a $0.450684 guard total. Neither short historical workload predicts the longer deep or meeting-review tasks reliably.

For planning the new tasks, assume 30,000 aggregate fresh input tokens and 4,000 billed output tokens per logical episode, across all main/reader calls and both sessions where applicable. That is $0.10 per episode. This is an allowance assumption, not measured consumption or a per-call context size.

| Stage | Workload | Token-based estimate | Proposed allowance |
|---|---|---:|---:|
| Offline preparation | Fixtures/scorers/checks | $0 model fees | $0 |
| Existing deep development pilot | 24 logical trials, 32 sessions | $2.40 | $5 |
| Meeting-review pilot | 12 cases x 2 configurations | $2.40 | $5 |
| Main study | 60 cases x 2 configurations x 3 repeats | $36 | $60 |

Total planned token estimate: $40.80; staged allowance: $70, with no approval implied. If mean usage doubles, the main study will exceed its allowance and stop early. Re-estimate after each pilot instead of promising completion inside the cap. A model judge is optional and excluded; for example, 120 judgments at 4,000 input / 500 output tokens each would add about $1.56 on this model, before retries.

The existing seven-step ceiling is not a complete dollar bound: reader calls, multiple tool calls per response, growing inputs and failed requests matter. Shared-ledger reservations must cover all model requests. Validate pricing and reservation adequacy for the selected context/cache/reasoning settings before execution; the ledger is a best-effort spending guard, not a provider-enforced billing cap. Apply per-request limits, bounded tool fan-out and a cumulative usage allowance; stop on missing usage or errors. Keep paid-provider retries disabled unless explicitly bounded and accounted for.

## Isolation and book integration

Construct Registry directly with synthetic sources, local artifacts, temporary memory and recording/fake action handlers. Do not bootstrap real Gmail, Calendar, Drive, MCP servers or shell tools from the user’s configuration. A model may propose a synthetic send_note; it cannot send an email or invitation. Keep all attack content and secrets synthetic. Do not read or print credentials during preparation.

The book should link to the eventual versioned application protocol and distinguish model proposals from host-enforced safety. Preserve historical results and their original denominators. This plan adds no runtime behavior and no claim of new measured improvement. All evaluation execution remains deferred.
