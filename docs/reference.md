# Reference

Scheduled runs, how the code is organised, every setting, and how to work on it.

[Back to the README](../README.md)

## Run it on a schedule

Because unattended runs refuse anything not allowlisted, name what the job may do. A cron line for a brief every weekday at 8:

```cron
0 8 * * 1-5 cd ~/atrm-workspace && ~/atrm/.venv/bin/atrm run "Prepare today's brief" --skill daily-brief --session daily --approve write_file --quiet >> brief.log 2>&1
```

The exit status is 0 when the task finished, 2 when it hit the step limit, 3 when the model stopped early, and 1 on an error.

## How it works

```text
instructions + date + memory + skills      task + session history
        (built to a budget)                         │
                 └──────────────┬───────────────────┘
                                ↓
                    Anthropic Messages API  ←────────────────────┐
                                ↓ tool calls                     │
                  schema validation → approval                   │
                                ↓                                │ results, deduped,
   workspace tools / MCP tools / memory / sub-agents             │ bulk moved to
                                ↓                                │ the scratchpad
                           result gate  ─────────────────────────┘
                                ↓ no more tool calls
                           final answer → session saved, run recorded in memory
```

| File | Owns |
|---|---|
| `agent.py` | The loop, the system prompt, stop handling, usage totals, history summarising, sub-agents |
| `memory.py` | The long-term memory store and the `remember` and `recall` tools |
| `context.py` | The budgeted prompt builder, the scratchpad, the result gate and tool selection |
| `tools.py` | The tool registry, validation, approval, and the six workspace tools |
| `mcp.py` | Connecting to servers, naming and registering their tools, flattening results |
| `auth.py` | OAuth sign-in for remote servers, the redirect listener, and token storage in the keychain |
| `google.py` | Read-only sign-in to Google and the Gmail, Calendar and Drive read tools |
| `safety.py` | Hidden-text removal, provenance of an action's arguments, the quarantine reader's briefs and vault, and the action log |
| `skills.py` | Loading built-in and user skills |
| `settings.py` | Adding and removing MCP servers in `atrm.toml` for the web interface, with tokens kept in `.env` |
| `server.py` | The web interface's server: an AG-UI endpoint that streams what the agent does and pauses for approvals |
| `run_journal.py` | The per-call run journal, recovery of interrupted tool calls, and the single-writer session lock |
| `cli.py` | Settings, `.env`, sessions, the trace, and the `init`, `doctor`, `login`, `logout`, `skills`, `memory`, `context`, `actions`, `recovery`, `ui`, `run` and `chat` commands, and the session setup both interfaces share |

Design points:

- **Tool arguments stay one dict.** A handler receives the model's arguments as a single value, so nothing the model sends can change which tool runs. An allowlisted tool cannot be used to reach another tool on the same server.
- **Progress is saved after every step, and each tool call is journaled.** An interrupted run keeps what it did. A history that ends on tool calls with no results is closed on the next run with what the run journal knows about each call (stored result, did not run, or outcome unknown), so the record stays append-only and truthful. See [interrupted runs](run-recovery.md).
- **Early stops are answers, not crashes.** A reply cut off at the output limit, a refusal or a full context each end the run with a plain explanation and a distinct exit status.
- **The prompt prefix is cached.** The system prompt carries the date at day precision and the tools are sent in a fixed order, so each step reuses the cached prefix of the one before.
- **Long sessions are summarised.** When a session's context passes `compact_at_tokens`, the older history is replaced by a summary, the latest exchanges are kept, and the full transcript is archived beside it. `--compact` does it on demand.
- **The prompt is built once per session.** A memory saved part-way through a chat takes effect from the next session, so the cached prefix is not thrown away mid-conversation.
- **Injection is contained, not just discouraged.** Outside content is marked, and reading any suspends the allowlists for the rest of the session and for anything written during it. The tests use a scripted model that obeys every injected instruction, and assert that nothing it tries gets through.
- **MCP results are sent as text.** The model reads a tool's text output, not the protocol envelope around it.

## Model providers

He runs on Anthropic's models by default. To use OpenAI's or Google's Gemini, set the provider and a model in `atrm.toml` and put that provider's key in `.env`:

```toml
provider = "openai"                # or "gemini"
model = "gpt-6.2-astra"            # for Gemini, for example "gemini-4-hydrogen"
web_research_model = ""            # the main model reads the pages, or name a smaller model from the same provider
```

```sh
# .env
OPENAI_API_KEY=...                 # or GEMINI_API_KEY=...
```

`atrm doctor --live` then makes one small call to check the key and the model. In the web interface the same change is made under **Settings → Engine & model**.

When the model is changed from the page, the prices under `[pricing]` are marked as the earlier model's (`for_model`), and no cost is shown until you enter the new model's prices and remove or update that line. A smaller model named for web research or sub-agents is ignored if it plainly belongs to another provider.

Everything else is the same: tools, approvals, the handling of outside content, memory, sub-agents, skills and the web interface. Conversations are saved in one format whatever the provider, so a session started on one can be continued on another.

- **Prices.** Set the prices under `[pricing]` to your model's, and `small_input` and `small_output` to those of any smaller model you name for `subagent_model` or `web_research_model`. OpenAI and Gemini cache a repeated prompt by themselves, so there is no cache-write charge.
- **Web research.** OpenAI uses its own web search, and Gemini uses Google Search. Google Search takes no limit on searches and no list of sites, so `web_research_max_searches` does not apply to it, and a site filter is passed as part of the question. Its sources are links through Google that lead on to the page.
- **OpenAI-compatible servers.** With OpenAI itself he uses its Responses API, which its current models need for tool calls. `base_url` points him at another server that speaks the older Chat Completions API, such as a local model: `base_url = "http://localhost:11434/v1"`. No key is needed when `base_url` is set. Web research needs OpenAI itself. A model has to be good at calling tools for him to be useful.
- **How it is built.** The agent is written against one interface, Anthropic's `messages.create`. `providers.py` presents that interface for each other provider and translates every request and reply, so nothing else in the code knows which provider is in use. It calls the providers' web APIs directly and adds no dependency.

## Without an API key: Claude Code or Codex

If you already use Claude Code (with a Claude plan) or Codex (with a ChatGPT plan) on this machine, he can run on that sign-in instead of an API key. Set the engine in `atrm.toml`, or start a new folder with it:

```sh
atrm init --engine claude-code     # or --engine codex
atrm doctor --live                 # checks the program is installed and signed in, then makes one small call
```

```toml
engine = "claude-code"             # "codex", or "api" (the default) for a provider API key
model = "sonnet"                   # Claude Code: sonnet, opus or haiku. Codex: a ChatGPT model, e.g. gpt-6.2-astra
# engine_path = "/path/to/claude"  # only if ATRM cannot find the program
# engine_timeout_seconds = 1800    # the longest one task may take, approvals included
```

In the web interface the same choice is under **Settings → Engine & model**, which shows whether each program is installed and signed in. Nothing goes in `.env`, and ATRM never reads or copies the program's own sign-in.

**What stays the same.** The engine supplies only the model. It is started with all of its own tools turned off (no shell, file editing, web search, apps or MCP servers of its own) and is given ATRM's tools instead. Every call it makes comes back to ATRM, which checks it, asks for your approval, runs it and records it exactly as with an API key: allowlists, outside-content marking and quarantine, the action log, run receipts and recovery all apply. A refused or denied call is reported back to the model as such. Sessions are saved in the usual format, so a conversation can move between engines.

**What is different.**

- **Usage.** Requests count against your Claude or ChatGPT plan's limits. There is no per-request cost, so no price is shown, and `[budget]` (which meters API requests) must be off.
- **Steps.** `max_steps` limits ATRM tool calls per task. The engine runs its own loop between them.
- **Web research.** `web_research` uses the provider API's search, so it is not offered. Add a read-only search MCP server instead.
- **Speed.** Each task starts the program afresh (a few seconds). Sub-agents and the quarantine reader each make their own short call.
- **Finding the program.** ATRM looks at `engine_path`, then `ATRM_CLAUDE_PATH` / `ATRM_CODEX_PATH`, then `PATH`, then where the installers and desktop apps put it (for Codex, inside the ChatGPT or Codex app).
- **How it is built.** `local_engines.py` finds and checks the programs. Codex runs as `codex app-server` with ATRM's tools given as dynamic tools (`codex_engine.py`). Claude Code runs in print mode with ATRM's tools on a private MCP server, `engine_mcp.py`, that hands each call back to ATRM over a local socket (`claude_engine.py`).

## Settings

`atrm.toml`, with paths relative to the file:

| Setting | Meaning |
|---|---|
| `model` | The model to use. The example uses `claude-sonnet-5-5`. |
| `engine` | `api` (default: a provider API key in `.env`), `claude-code` or `codex` (that program's own sign-in, no key). See [without an API key](#without-an-api-key-claude-code-or-codex). |
| `engine_path`, `engine_timeout_seconds` | Where the `claude` or `codex` program is, if ATRM cannot find it, and the longest one task may run on it (default 1800). |
| `workspace` | The only folder the built-in file tools can read or change |
| `skills_dir` | Your own skills |
| `max_steps` | Model turns per task, 1 to 100 |
| `max_tokens` | The longest single reply |
| `auto_approve_tools` | Tools that run without asking, until outside content is read |
| `allow_after_untrusted` | Tools that keep running unasked even after outside content is read |
| `max_actions_after_untrusted` | The most changing actions a task may take after outside content is read |
| `untrusted_paths` | Workspace folders that hold outside content |
| `quarantine_outside_content` | `"auto"` (the default), `"all"` or `"off"`: which outside content a tool-less model reads on the agent's behalf |
| `egress_max_chars` | After outside content, a tool that can send asks before sending more than this |
| `compact_at_tokens` | Summarise a session's history past this size |
| `memory`, `memory_budget_tokens`, `record_episodes` | Long-term memory on or off, how much of it goes in the prompt, and whether each run leaves a record |
| `offload_chars` | A tool result longer than this goes to the scratchpad |
| `max_tools` | Offer only the best-matching tools when there are more than this |
| `web_research`, `web_research_max_searches` | Web research on or off, and the most searches per question |
| `subagents`, `subagent_model`, `subagent_max_steps`, `max_subagents` | Sub-agents on or off, their model, and their limits |
| `token_store` | Where OAuth tokens are kept: `keychain` (the default) or `file` |
| `[google]` | Read-only Gmail, Calendar and Drive: the OAuth client and which services |
| `[pricing]` | Prices per million tokens, used only to print what a run cost |
| `[mcp_servers.*]` | One block per MCP server |

## Development

```sh
pip install -e '.[dev]'
ruff check .
pytest -q
```

The tests drive the full loop with a scripted model: approvals, the allowlist, workspace escapes, early stops, saving and resuming, summarising between runs and part-way through one, memory (add, update, skip, forget, and reaching the next session), prompt injection (an obedient model against hostile mail, files, scratchpad entries and sub-agent replies; hidden text; tools that can send; where an action's arguments came from; the quarantined reader, what it applies to and its follow-up questions; skill tool limits; the action cap and log), web research (the isolated call, its sources, and the review of the question), the web server (streaming, approvals that pause and resume, access control, adding and removing connections), the Google connector against a fake Google (sign-in, refusing a token that can do more than read, renewal, every tool, and that every API request was a read), the scratchpad and result gate, tool selection, sub-agents running side by side with read-only tools, the command line, OAuth sign-in against a local authorization server, and a real MCP server over stdio, including the check that a pre-approved tool cannot be redirected to another. They need no API key. `atrm doctor --live` is the check that uses yours.

A GitHub Actions workflow is in `ci/github-actions.yml`. To enable it, copy it to `.github/workflows/ci.yml`.

References: [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) and [Anthropic tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview).

### Native-engine result and context accounting

Codex commentary is streamed separately from its final answer. Structured helper results
(quarantine readers, delegation and history summaries) parse only that final answer; commentary
is never prepended to JSON. Older app-server events without a phase use the latest message.

Claude Code context tracking includes fresh input, cached reads, cache creation and output from
the latest reported assistant request. Older CLI streams that report only cumulative usage use
that total as a conservative context bound, so automatic history compaction can still trigger.
This context bound does not add tokens to the reported usage totals or invent a subscription bill.

Claude Code sign-in detection uses the same environment as execution: API-key and alternate-cloud
routing variables are excluded from the child process without changing the calling shell. Readiness
requires a `claude.ai` account login on the first-party provider. API-key-only or unknown authentication
is not advertised as subscription access. Sign in with `claude auth login`, then refresh the status.
