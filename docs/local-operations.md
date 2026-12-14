# Offline contracts and local operations

`atrm ops eval --max-steps 2 --output report.json` runs nine versioned contracts against the actual
runtime with scripted providers. It works without a project config or API keys. Reports are private
and existing outputs are never overwritten. Passing these authored cases does not establish
live-model quality, general security or real-account delivery.

`atrm ops inspect` reports control-state compatibility and the effective loop ceiling.
`atrm ops diagnose` reads retained journal, budget, child-job and Google action receipts. Findings
link to receipt IDs and recommend inspection, not automatic replay or invented lessons.
`atrm ops pause` blocks new tasks (including delegated task admission), new side-effecting tool
admissions and new Google write claims in cooperating normal CLI/web sessions. Already-admitted
work may finish; this is not worker termination or remote rollback. Read-only inspection remains
available. `atrm ops reconcile ACTION_ID` explicitly reads provider evidence for an uncertain
create while paused, using an already configured sign-in; it never signs in automatically or writes
to the provider. `atrm ops resume` explicitly permits new admissions after inspection.

The reviewed profile workflow supports **only max_steps**, bounded by the existing host
configuration. It cannot change credentials, connector permissions, approval grants or application
code. Chat can inspect, prepare, compare offline and record an exact approved review through
the [runtime-review skill](agent-led-runtime.md). Pause, resume, activation and rollback remain
direct CLI/web controls; no runtime chat tool exposes them:

The equivalent direct CLI path is:

1. `atrm ops prepare --max-steps 2` returns an immutable candidate ID.
2. `atrm ops evaluate CANDIDATE` saves fixed baseline and candidate contract results and returns an evaluation ID.
3. `atrm ops review CANDIDATE --evaluation EVALUATION --decision approve` records an exact host decision.
4. `atrm ops pause`, then `atrm ops activate CANDIDATE --review REVIEW`, then `atrm ops resume`.
5. Pause again before `atrm ops rollback`; the previous supported profile is retained. `--baseline`
   explicitly restores the current host configuration, including after a code upgrade.

Evaluation/review/candidate artifacts are content-addressed private files. Activation checks the
complete case inventory and candidate, workspace, source/environment, host configuration and
baseline-profile identities. Failed, missing, unknown or unrelated evidence cannot authorize it.
Profiles apply at task admission, not mid-task. A code/config change invalidates old activation
proofs; unsupported state versions fail closed rather than migrate implicitly. Historical artifacts
are retained unchanged. Release intents count as applied only when referenced by atomic control
state history; there is no cross-file or cross-system transaction guarantee.

These controls serialize cooperating local processes with a stable lock. Direct low-level library
callers must supply LocalOperations to participate; legacy eval adapters keep their original
protocol. A user with filesystem access can replace private state, so this is not a multi-tenant
security service, a distributed fence or an autonomous deployment/learning system.
