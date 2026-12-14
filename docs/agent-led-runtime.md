# Agent-led runtime review

Use Runtime controls → **Review runtime in chat**, or select the bundled
`runtime-review` skill. For example:

> Explain my current runtime limits. Prepare a proposal for a two-step limit,
> then ask me before running its offline comparison. Do not activate anything.

The skill exposes only four parent tools and `read_skill`. It reuses LocalOperations,
its private content-addressed artifacts, source/environment identity, existing fixed
contract runner and exact review/activation checks. It does not introduce a second
profile store or a general command dispatcher.

## Implemented flow

- `runtime_inspect` reads current compatibility, pause state, effective limit,
  retained findings and saved candidates/comparisons/reviews. It runs no checks,
  writes no control state and makes no provider/model calls. Incompatible or
  corrupt artifacts remain explicitly unusable. Each inventory is bounded to 50
  sorted artifact names per family, with truncation reported; this is not a
  chronological list and omitted identities must not be guessed.
- `runtime_prepare` saves only the requested max_steps proposal (1–100), including
  the baseline and host ceiling. The effective proposal is clamped to that ceiling;
  requesting 99 with a host ceiling of 20 cannot expand it. Active limits do not change.
- `runtime_compare` requires a concrete saved candidate and its unchanged review
  snapshot. Registry approval precedes running the existing nine scripted contracts
  separately for the recorded baseline and proposed effective limit. It saves only
  comparison evidence. The skill requires an explicit user request; tool guidance
  alone is not proof that a model will always interpret that request correctly.
- `runtime_review` requires the exact unchanged comparison snapshot and explicit
  approve/reject decision, presented in an approval card. The backend validates
  source/configuration/workspace and the complete passing case inventory before
  approval. Failed, unknown, incomplete or unrelated evidence cannot authorize it.
  Rejection can be recorded against matching nonpassing evidence. Recording a review never activates a profile.

Internal candidate/comparison/review identities come from saved results. The user
chooses by setting and context, not by copying IDs. Approvals show the requested
and effective limit, baseline, host ceiling and separate contract counts. Full
bound records remain expandable. Existing configured registry approval rules still
apply; removing the blanket session-approval button is not an unbypassable remote
security boundary.

## Direct safety controls

Runtime controls retains **Pause new work**, **Resume work**, **Restore profile**
and activation. Saved compatible approved reviews have a **Review activation**
button that fills identities internally and shows the exact setting/evidence.
Activation remains a separate direct confirmation and the backend still requires
paused admissions, exact approval and an unchanged baseline. Resuming is another
direct decision. Advanced direct proposal/comparison/review forms remain available.

Chat cannot start a new task while admissions are paused. Use the direct controls
for inspection and resumption; the assistant cannot unpause itself. Pause blocks
new cooperating admissions, not already admitted work or remote effects. No chat
runtime tool can pause, resume, activate, roll back or mutate arbitrary settings.
The scoped skill also excludes shell/file-write escape routes; this is not an OS
sandbox for arbitrary unrestricted agents or local filesystem users.

## Evidence and limits

These comparisons run fixed authored contracts with scripted providers. Passing
nine cases does not show useful live-model behavior, general security, production
reliability or improved outcomes. They do not authorize live evals, model spending,
provider operations, automatic repairs or rollout. Findings remain retained local
observations, not proof of current provider state or permission to retry an effect.

Offline tests exercise real local proposal/comparison/review artifacts, denied
approvals, exact snapshots, invalid/failed/unknown/unrelated evidence, code changes,
corrupt inventory and the direct paused-activation gate. Mocked browser journeys
check readable reviews and identity-free direct selection. No live sources, account
sign-in or LLM calls were used; historical evaluation evidence is unchanged.
