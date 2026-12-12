# Memory, context, sub-agents and skills

How he remembers across sessions, keeps a long task within budget, hands off research, and learns a workflow.

[Back to the README](../README.md)

## Memory

ATRM remembers across sessions, in a file you can read and edit: `.atrm/memory.jsonl`.

| Kind | What it is | How it gets there | Where it is used |
|---|---|---|---|
| Procedure | How you want things done: "Write dates like 3 Dec 2026" | The agent saves it with `remember` when you state a standing preference, and asks first | In the prompt of every session, as a standing instruction |
| Fact | Something true about you or your work: "My manager is Priya" | The same way | In the prompt of every session |
| Episode | A one-line record of a run: the date, what you asked, how it ended | Written automatically after each run | Searched on demand with `recall` |

```sh
atrm run "From now on write dates like 3 Dec 2026, and note that my manager is Priya."
atrm memory                       # see what is remembered
atrm memory add "I work in Pacific time" --key timezone
atrm memory forget f353c40d       # remove one, by id
atrm memory --episodes            # include the records of past runs
```

- **Saving reports what it did.** `remember` returns `add`, `update` or `skip`. A memory with the same `key` replaces the earlier value, and the old value stays on file as history. Saying the same thing twice is skipped.
- **A budget, not a dump.** At most `memory_budget_tokens` of memory goes into the prompt: procedures first, then the newest facts. What does not fit is left out with a count, and stays reachable through `recall`.
- **No match returns nothing.** `recall` matches words (with simple stemming), not meaning. An unrelated question retrieves nothing instead of the least-bad memory. `recall` can also list the most recent runs when you do not know how one was worded.
- **Forgetting is real.** `atrm memory forget` removes the line from the file. Set `memory = false` to turn memory off.

## Keeping the context small

A model only knows what is in its context, and it gets worse and dearer as that fills with bulk. ATRM decides what goes in.

| Job | What ATRM does |
|---|---|
| Keep bulk out | A tool result over `offload_chars` is saved to a scratchpad file. The agent sees the first lines and a reference, and reads the part it needs with `read_scratch`, by line range or by phrase. |
| Do not repeat | A result identical to an earlier one becomes a one-line pointer to the first copy. |
| Read in parts | `read_file` returns up to 500 lines or 40,000 characters and says how to get the rest. `search_files` finds the lines, and the files, worth opening. |
| Offer the right tools | With more than `max_tools` tools, as several MCP servers can add, only the best matches for the task are offered. The built-in tools always are. |
| Fit the prompt to a budget | The system prompt is built from named sections by priority. `atrm context "task"` prints each section's size and whether it was included, trimmed or dropped, without calling the model. |
| Shorten a long conversation | Past `compact_at_tokens`, the older history is replaced by a summary. The latest two exchanges are kept word for word, and the full transcript is archived. This happens between runs and, on a long task, part-way through one. |
| Keep task state | `save_note` records the plan and findings of a long task. Notes are carried across summarising unchanged. |

```text
$ atrm context "Compare our vendor contracts"
System prompt sections:
  included    132  Instructions
  included      9  Date
  included     19  Workspace
  included    113  Delegation
  included    115  Long-term memory
  included     91  Skills
Tools: 12 of 12 offered, about 1,044 tokens
Total before the conversation: about 1,524 tokens
```

Results are changed only on their way into the history. What is already recorded is never rewritten, so the prefix the provider caches stays valid from one step to the next.

## Sub-agents

For research that means reading a lot, ATRM can hand a self-contained task to a sub-agent with `delegate`. The sub-agent starts with an empty context, has only tools that never ask and cannot send (listing, reading, searching, the Google read tools, and read-only tools of MCP servers you marked `local_only`), works to its own step limit, and returns only its findings. The reading it did stays out of the main conversation.

```text
$ atrm run "For each of our four vendor contracts, find the termination notice period. Use a sub-agent per contract."
  → list_files(recursive=true)
    ✓ 5 items
  → delegate(task=Read the file contracts/acme-msa.txt in the works…)
  → delegate(task=Read the file contracts/globex-msa.txt in the wor…)
  → delegate(task=Read the file contracts/initech-msa.txt in the wo…)
  → delegate(task=Read the file contracts/northwind-msa.txt in the …)
    [sub 2] → read_file(path=contracts/globex-msa.txt)
    [sub 2]   ✓ 32,365 chars
    [sub 3] → read_file(path=contracts/initech-msa.txt)
    ...
```

- **Side by side.** Sub-agents asked for in the same step run concurrently. Everything else runs in order, because an approval question can only be asked one at a time.
- **Read-only by construction.** A sub-agent is given no tool that needs approval, so it cannot write files, save memories or start sub-agents of its own.
- **Bounded.** `subagent_max_steps` limits each one and `max_subagents` limits how many a task may start. One that runs out of steps says so in its reply.
- **Counted.** Their tokens are included in the run's usage line. `subagent_model` can name a smaller, cheaper model for them.

Sub-agents cost tokens: each one pays for its own reading. They are worth it when the reading is large and the answer is small. Set `subagents = false` to turn them off.

## Teach a skill

In the web interface, open **Skills**: press **New skill** to write one, **Customise** to change a built-in one (your version replaces it, and deleting yours brings the original back), and **Use** to have him follow one for what you ask next. The header shows the skill in use until you switch it off.

A skill is a file, so you can also create `skills/<skill-name>/SKILL.md` next to `atrm.toml` yourself:

```markdown
---
name: meeting-prep
description: Prepare for a meeting from past notes about the people and the account.
---
1. Search the workspace for the company and the attendees' names.
2. Summarise the last three interactions and anything promised and not delivered.
3. Propose three questions to ask.
4. Save prep/<company>.md with write_file.
```

```sh
atrm skills
atrm run "Prep for Thursday's Northwind call" --skill meeting-prep
```

A skill can name the only tools it may use, as a `tools:` list in its header, with `*` as a wildcard (`tools: [read_file, search_files, write_file, "gmail_*"]`). While it runs, nothing else can be called. A skill of your own with the same name as a built-in one replaces it. Skills guide the model; their actions pass through the same validation and approval as everything else. Scripts and other files in a skill folder are not run or loaded. To add a native tool, register a `Tool` with a JSON Schema, an async handler that takes the arguments as one dict, and an approval policy (see `tools.py`).

### Memory lifecycle and freshness

Normal CLI and web sessions refresh standing memory before each model request. An unchanged
standing view keeps the cached prompt. Corrections and forgetting in another session therefore
apply within a long task as well as between tasks. Delegated workers do not receive standing
memory by default; host callers supplying memory should pass a callable for a current view.

`atrm memory show ID_OR_KEY` reports provenance, generation, expiry and status.
`atrm memory correct ID "replacement"` makes an explicit user-authorized correction.
`atrm memory add "temporary fact" --key notice --expires 2027-01-01T12:00:00Z` adds optional
fact expiry. Facts and preferences without an expiry remain permanent.

Normal sessions store memories derived after source reads as observed claims. They remain
searchable and labelled with historical source observations, but do not become standing
instructions or replace user-authorized preferences. Explicit CLI correction can authorize a
new standing value. A recorded observation is evidence of a past read, not a grant or proof that
a source is still current. Approval and quarantine checks continue to apply. The low-level
`memory_tools` API preserves legacy behavior unless its host sets `observe_sources=True`;
normal application registration always enables it. Historical eval adapters keep their old policy.

Cooperating processes use a stable lock and durable generation counters. Stale updates are
rejected; unrelated session records merge with current data. Forgetting removes the selected
record from JSONL and current derived views and never revives its previous value. This does
not erase transcripts, archives, backups or forensic filesystem copies.

Content and generation metadata are separate private files. Publication is fail-closed, not a
cross-file atomic transaction: an interruption between replacements or lost/corrupt generation
metadata makes the store unavailable until a known-consistent pair is restored. It never
reconstructs lower counters from incomplete history. Keep the content, metadata and lock marker
together when backing up the store. These local controls assume cooperating writers; they do
not defend against a user deliberately replacing all private state.
