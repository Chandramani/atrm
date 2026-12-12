# Interrupted runs and tool-call recovery

A run can stop part-way: you press Ctrl-C, close the web page during an approval, the process
crashes, or the machine sleeps. ATRM then has to tell the model what happened to the tool calls it
had asked for, without claiming more than it knows.

## The run journal

Every `atrm run`, `atrm chat` and web conversation keeps a per-call journal in
`.atrm/run-journal.sqlite` (folder `0700`, file `0600`). For each tool call it records the session,
the run, the step, the call id, the tool and a hash of the tool name and arguments (the *binding*),
and moves through three states:

| State | Written when | What it means after an interruption |
|---|---|---|
| `admitted` | the model's batch of calls is received, before anything runs | **Did not run.** The handler was never started (for example, stopped at the approval question). |
| `dispatched` | just after approval, immediately before the handler starts | **Outcome unknown.** It may have taken effect. |
| `unobserved` | legacy pending call or synthetic repair has no matching receipt | **Outcome unknown.** Neither dispatch nor a result was observed. |
| `confirmed` | as soon as that call's result exists | **Result known.** The exact result the model would have seen is stored. |

Results are stored one call at a time: a finished call is durable before the next call in the same
step starts, and each sub-agent's result is stored as it finishes, whatever the others do. An
exception or a cancellation is never taken to mean "no effect".

## What the model sees on the next run

When a saved conversation ends on tool calls with no results, ATRM appends one result message
covering every call in that step, in order:

- a stored result, unchanged, when the call id **and** the binding match the journal;
- `Interrupted before this ran. It did not complete.` only for calls journaled as never started;
- otherwise an "outcome unknown" error telling the model not to assume either way and not to retry.

A handler that starts and then returns an error, raises or times out is different from one that never started. The
model saw that exact error (for example "did not finish within 30 seconds and was stopped"), and
recovery replays it unchanged, but the journal records its effect as unknown: the handler may have
written the file or sent the message before it failed. This includes a normally returned
`{"error": "effect outcome unknown"}`; an error result cannot establish that nothing happened.
Validation errors and approval refusals before dispatch do not create this barrier. For managed
Google writes, the existing action record remains authoritative even when a handler reports an error.

Conversations saved before the journal existed, or with no matching record, get "outcome unknown".
Before another write or CLI compaction, recovery persists an idempotent `unobserved` barrier with the
exact session, call id and binding. This also covers old synthetic `Interrupted before this ran. It did
not complete.` results without a matching receipt: their text is preserved, but is not evidence of no
effect. Matching admitted and confirmed receipts remain authoritative. Known read-only tools use the
current registry classification; unknown or unavailable old tools are conservative. Release uses the
same inspection and exact-identity workflow below and survives reopening.
Earlier messages are never rewritten. A recovered result from outside content keeps its untrusted
marking and taints the session again; recovery never clears taint, never adds to allowlists or
"always" answers, and never runs anything.

## Known pre-write rejections are settled

One kind of error after dispatch is known to have changed nothing: the builtin workspace file tools
(`write_file`, `append_file`, `edit_file`) refusing their arguments in ATRM's own code before any
user file or directory is changed. That covers a path that escapes the workspace or is hidden,
content over the size limit, and for `edit_file` a target that cannot be read or an `old_text` that
matches zero or several times. On both the legacy and the revisioned write path it also covers a
stale or mismatched `expected_revision`, the host strict-mode refusal (`require_revisions`) and a
target that is no longer writable, all checked before any directory is created.

"Changed nothing" means no workspace user data changed. ATRM's own metadata may still be touched:
the internal writer lock `.atrm-write.lock` in the workspace root is created and locked before these
checks run, and the journal records the call. That lock file is hidden from the file tools. The call is still an error: the model sees, and recovery replays, the
exact text (for example `ValueError: old_text must match exactly once; it matches 0 times`) with
`is_error` true. But the receipt is settled, so it is not listed by `atrm recovery` and does not
block a later write, in that run or after reopening.

Limits of this distinction:

- It applies only to the handlers registered by the builtin workspace tools, and only to the
  dedicated host exception raised at those checks. The same exception raised by a connector, MCP or
  plugin handler, or by a builtin tool replaced at runtime, is still an unknown effect.
- Fields in a returned result, such as `"effect": "none"`, are never authority: a returned error
  stays unknown whatever it says.
- Any error from the first `mkdir` onwards stays unknown: a failing `mkdir`, the `expected_revision`
  recheck after it, and every failure of the atomic replace (temporary file write, ownership,
  mode or extended-attribute copy, `os.replace`). So do a generic `ValueError` or `OSError`, a
  timeout and a cancellation.
- Existing journal rows are never reclassified: generic errors recorded before this change remain
  unknown until released with `atrm recovery resolve`.

## Unknown writes block a repeat

While a call that can change or send something has an unknown outcome (unobserved legacy call, interrupted after it
started, or returned an error, raised or timed out after it started), every new call in that session to a
tool that can change or send something is refused before any approval is asked, with a pointer to
`atrm recovery`. This applies under any call id and across tools, because `write_file`, `append_file`
and `edit_file` (or two connector tools) can repeat one effect under different names. Read-only
tools keep working, so the model can still look at the file or the other system. Check whether the earlier action took effect (look at the file, the mailbox,
the other system), then release it:

```bash
atrm recovery                                   # read-only list: session, run, call id, tool, binding
atrm recovery --session default --all           # include calls already released
atrm recovery resolve --session default --call CALL_ID --binding BINDING_HASH
```

`resolve` needs the exact session, call id and binding (and `--run` if the same call appears in two
runs). It records only that you released the call: the outcome stays labelled unknown, and the tool
can run again under the usual approval rules. Web conversations are sessions named `ui-<thread>`.
Deleting a web conversation removes its journal records.

Google Calendar and Drive writes are governed by their own authoritative record, keyed by
`action_id` (see [Google actions](google-actions.md)), and the run journal does not keep a second one.
An interrupted Google write is reported with what that record says. Repeating it with the same
`action_id` is left to that record, which reports or reconciles the earlier action rather than doing
it twice. A Google write with a new `action_id` is refused while an earlier Google write in the session
has a record in `executing`, `unknown` or `needs_review` state, until that call is resolved with
`atrm recovery resolve`. Because a connector tool might reach the same remote service as a Google
write, an open Google write also blocks other connector (network) tools, and an unknown connector
call also blocks Google writes, whatever their `action_id`. Only the workspace file tools
(`write_file`, `append_file`, `edit_file`) are independent of Google writes in both directions, since
neither can repeat the other's effect.

## One writer per session

Opening a session takes a local lock on it. A second `atrm` command or web page on the same session
fails at once with a clear message instead of recovering it at the same time. Different sessions
are independent. The lock is released when the session closes or the process ends.

## Limits

- This is local to one machine and one writer per session. It is not distributed fencing.
- It does not make remote execution exactly-once. A crash between an action's effect and its stored
  result leaves the outcome unknown by design; only inspection can settle it.
- Whether a tool "changes or sends something" comes from its declaration (`requires_approval` or
  `network`). An MCP tool wrongly declared read-only is treated as safe to repeat.
- Recovery covers the last unanswered step of a conversation. Unresolved calls remain listed by
  `atrm recovery` and keep blocking writes even after the history is summarised.

The supported migration boundary is application-produced legacy pending and synthetic repair
histories. This is not a claim of protection against arbitrary manually forged transcripts.
