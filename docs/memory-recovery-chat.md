# Memory and recovery through chat

The **Memory** and **Recovery & budgets** screens retain their direct controls.
Their chat entry buttons select the corresponding skill and return to chat without
sending a message or starting a model call automatically. Describe the topic or
interrupted task in ordinary language; the agent handles internal references.
Chat itself uses the configured model. Implementation verification used scripted
responses and authored local fixtures, never live models or accounts.

## Memory

Try “What do you remember about my meeting preferences?” or “Change my meeting
preference to afternoons.” The `memory-review` skill inspects the same MemoryStore
used by the UI, CLI and existing remember/recall tools. It distinguishes user
preferences from observed external claims, and can inspect a topic's history.
If a reference is ambiguous, ask by text/topic rather than by ID.

`memory_correct` and `memory_forget` require approval of the exact prior record.
The host checks it again during the mutation, including under the write lock.
A stale approval is refused; the agent must inspect and ask again, not substitute
another record. Corrections retain the existing generation/provenance behavior;
observed claims do not silently become instructions. Explicit approved correction
can promote an observed value through the existing correction path. If an active
user value already exists for the topic, the new exact-record path refuses to
overwrite that unseen value; inspect and approve that user record instead. New memories
still use remember and its source-origin checks.

Direct correction/forgetting works from each memory card. The target ID is filled
internally and not requested in the form; the exact record remains expandable.
These card actions also bind their prior record for stale-edit rejection. The
existing CLI/legacy direct API remain compatible; callers omitting an expected
record retain their older behavior. Forgetting is removal from active memory,
not a promise to erase transcripts, source receipts, backups or physical storage.

The `memory = false` setting still disables memory chat tools. Memory inspection
results are marked untrusted because observed content may include instructions.
New inspection tools are excluded from delegated children; this change does not
broaden their read access or let a child correct memory.

## Recovery

Try “Explain my interrupted work and what I should check before continuing.”
`recovery_inspect` reads unresolved call metadata, shared budget accounting and
child receipts using the existing local backends. It makes no provider lookup,
new model request or automatic sign-in. `recovery_review` identifies one exact
unresolved call and prepares review guidance. These are read-only tools, not
release/retry tools. The skill exposes no generic write, grant, budget-reset or
provider tool that could bypass this boundary.

A dispatched call without confirmed results has an unknown outcome. A timeout,
an error or an elapsed deadline does not establish that no effect occurred or
that a worker died. The UI can show original call arguments only when a retained
assistant tool-call input matches the journal's tool/call identity and binding
hash. Surrounding conversation text is not returned. Missing, malformed,
oversized, symlinked or mismatched transcript evidence stays unavailable. This
local consistency check is not independent provider authentication.

Use **Open direct recovery controls** from the chat card. Each unresolved-call
card selects its exact session/run/call/binding internally. Inspect retained
arguments (if available) and provider truth separately, then use **Inspect
release** and its explicit confirmation. Release records the user's decision to
permit another approved attempt; it does not retry, confirm success, restore a
grant or undo an external effect. Missing payload evidence is shown explicitly.

Failed/interrupted child cards retain a separate **Review retry** action and
confirmation. It may incur real model charges when the user deliberately invokes
it; the existing child attempt/shared-budget checks remain authoritative. Chat
cannot invoke that retry. Pause, stop, revoke and all Runtime controls remain
directly accessible; the new skills cannot change them. New recovery inspection
tools are not exposed to delegated workers.

## Verification limits

Offline tests exercise the actual Agent with scripted proposals, approved/denied
memory changes, exact-record conflicts, retained generation/provenance behavior,
unknown outcomes and payload binding. Browser fixtures exercise direct correction,
release confirmation and review cards with mocked API responses. They do not
establish live model interpretation quality, provider recovery correctness or
production reliability. All historical evaluation records remain unchanged.
