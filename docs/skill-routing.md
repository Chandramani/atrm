# Automatic workflow discovery and routing

Normal CLI/web requests now pass through a local router before compaction, model
requests, task budgets or tools. Clear supported phrases select an existing bundled
skill; the usual Agent/engine then applies that skill's instructions and Registry
scope. No routing model, embedding request or new provider integration was added.
The lower-level Agent.run API remains explicit for retained experiments and callers.

Examples:

| Request | Route |
| --- | --- |
| Find remote engineering roles | job-search |
| Remember my preference for morning meetings | memory-review |
| Explain my runtime step limit | runtime-review |
| Review interrupted work | recovery-review |
| Draft a skill for my notes | skill-authoring |
| Create an event in my calendar | google-actions |
| Connect Gmail with read-only access | connection-guide |
| Prepare today's brief | daily-brief |
| Help me with Google | Clarify before running |
| Find jobs and remember my preference | Clarify which workflow to handle |
| Continue / reject them | Clarify rather than inherit a previous scope |

The matching rules are deliberately lexical and conservative, not semantic intent
understanding. They can miss phrasing or ask unnecessary questions. Unmatched
ordinary requests use the existing general-assistant tool catalog; general mode
is not a narrow skill scope. It does not inherit the last automatically chosen
skill. Short referential follow-ups and recognized but underspecified domains ask
for clarification. Quoted lines/code fences are omitted from matching as lexical
hygiene, not as a general prompt-injection defence.

## Clarification and discovery

Ambiguity returns `needs_clarification`, zero steps and zero model usage. No task
budget, episode memory or provider operation is created by that response. The
private transcript retains the question; no automatic compaction runs first.
Pauses still block new requests, including this local clarification.

A choice is bound to a session-local request identity, original user task and
fingerprints of offered skills. It resumes that task with an explicit note to
handle only the chosen workflow. It cannot substitute a task from another chat,
reuse an already consumed choice or run a changed skill. A fresh request clears
pending clarification. Restart/reload of the backend session also invalidates the
pending choice; restate the original task rather than recovering it from source text.
No historical assistant/tool/provider content is used to choose a route.

The UI shows the selected workflow and its existing tool patterns. Custom skills
are listed in the override selector. An explicit skill name or a conservative
multiword custom-description match can offer a confirmation choice. Automatic
execution only selects bundled skills with a declared scope. User replacements
of bundled skills therefore require confirmation or manual selection; they are
never silently treated as the bundled definition. A named unrestricted custom
skill remains unrestricted if the user explicitly chooses it.

## Manual override

The Workflow selector offers **Automatic for each request**, each installed skill,
and **General assistant (manual)**. A manual selection applies to subsequent new
requests until changed; changing the selector does not run a task or grant access.
It is disabled while the client reports a run in progress and resets when switching chats.
A pending approval remains bound to its original run and scope: the server rejects
new messages until it is answered, regardless of a newly selected override.
If a clarification is pending, selecting a different manual override does not
silently replay the old task: restate it, or return to Automatic and use its bound
choice buttons. General mode uses the normal catalog and is explicitly labeled.

CLI equivalents:

```sh
atrm run "Find remote engineering roles"
atrm run "Find remote engineering roles" --skill job-search
atrm run "Continue the previous general task" --no-skill
atrm context "Find remote engineering roles"
```

`context` previews the same selection without a model call. `run` exits with code
4 for a clarification, rather than claiming task success. In an open `chat`
session, replying with an offered skill name (or `use NAME`) consumes the bound
choice. A new one-shot CLI process has no pending choice: repeat the complete
request with `--skill NAME`. Existing explicit skill workflows remain available.

## Authority and offline evidence

Routing changes no Tool definitions, grants, allowlists, account consent or direct
safety controls. Existing Registry scope filtering and execution checks still
refuse out-of-scope calls, even when a scripted model tries one. Approvals remain
required under the configured policy. Session allow rules retain their existing
meaning. Choosing a skill is not approval of its future action payloads.

Offline tests cover supported phrases, ambiguous/negative requests, custom skill
discovery, source-text exclusion, request/revision/session binding, stale choices,
manual/general override, actual Registry scope refusal and an actual web approval
interrupt/resumption. Mocked browser journeys check visible choices, no automatic
requests, manual overrides, busy controls and narrow layout. These are authored
cases, not measured live-model routing accuracy or general security guarantees.
No live source/model calls or historical evaluation rewrites are part of this change.
