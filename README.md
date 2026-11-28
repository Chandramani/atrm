# Son of Anton

A personal agent that runs on your machine. Give it a task and a folder of your notes and documents; it works through the steps with an LLM, the tools you allow, and reusable skills, and it asks before it changes anything.

It is a command-line program in about 1,300 lines of Python. You bring an Anthropic API key. Other sources and actions plug in through MCP servers.

## Start in five minutes

Requires Python 3.11 or newer.

```sh
git clone https://github.com/Chandramani/son-of-anton.git
cd son-of-anton
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'

mkdir ~/anton && cd ~/anton      # any folder you like
anton init                       # writes anton.toml, .env and workspace/notes/sample.md
```

Put your key in `.env` (`ANTHROPIC_API_KEY=...`), then check the setup. `--live` makes one small call to the model:

```sh
anton doctor --live
```

It reports each part of the setup, in this form:

```text
ok   config     /Users/you/anton/anton.toml
ok   key        found
ok   workspace  /Users/you/anton/workspace (1 files)
ok   skills     3 built in, 0 of your own
ok   model      claude-sonnet-5-5 answered 'ready' in 1.4s
```

Now give it something to do:

```sh
anton run "What do I have coming up this week?"
```

While it works it prints each step, then what the run used, then the answer, in this form:

```text
  → search_files(query=Thursday)
    ✓ 96 chars
  → read_file(path=notes/sample.md)
    ✓ 412 chars
2 steps · 6,480 tokens in (4,112 from cache) · 180 out · $0.006
You have a renewal call with Northwind on Thursday at 3pm...
```

The steps and the usage line go to stderr and the answer to stdout, so `anton run "..." > answer.md` saves only the answer. `--quiet` hides the steps.

## Three things to use it for

Put your own notes, documents and PDFs in `workspace/`. These three skills are built in.

**A daily brief.** Reads your notes, finds what is due or scheduled, and saves `briefs/YYYY-MM-DD.md`.

```sh
anton run "Prepare today's brief" --skill daily-brief --session daily
```

**A weekly review.** Reads the last seven days of notes and briefs, sorts them into done, in progress, blocked and dropped, and proposes three priorities.

```sh
anton run "Review this week" --skill weekly-review --session weekly
```

**Questions over a folder of documents.** Searches first, reads the passages that match, and answers with the file and line each point came from. Works on text, Markdown and PDF.

```sh
anton run "What notice period do our vendor contracts require?" --skill research-folder
```

For a back-and-forth conversation, use `anton chat --session personal`. `/exit` ends it. A session remembers earlier turns; `--new` starts it afresh and keeps the old transcript.

## Approvals

Reading and searching the workspace never asks. Anything that changes something does: writing, appending to or editing a file, and every MCP tool you have not allowlisted.

```text
Anton wants to run write_file:
  path: briefs/2026-11-30.md
  content: # Monday 30 November ...
Run it? [y]es / [a]lways this session / [N]o:
```

To allow a tool without being asked:

| Where | How | Lasts |
|---|---|---|
| At the prompt | answer `a` | this run |
| On the command line | `--approve write_file` (repeatable) | this run |
| In `anton.toml` | `auto_approve_tools = ["write_file"]` | always |
| Per MCP server | `auto_approve_tools = ["list_notes"]` in its block | always |

`--yes` allows everything for one run. When there is no terminal to ask in, an action that needs approval is refused, and the run says which tool and how to allow it.

### Run it on a schedule

Because unattended runs refuse anything not allowlisted, name what the job may do. A cron line for a brief every weekday at 8:

```cron
0 8 * * 1-5 cd ~/anton && ~/son-of-anton/.venv/bin/anton run "Prepare today's brief" --skill daily-brief --session daily --approve write_file --quiet >> brief.log 2>&1
```

The exit status is 0 when the task finished, 2 when it hit the step limit, 3 when the model stopped early, and 1 on an error.

## Connect sources and actions through MCP

Each `[mcp_servers.<name>]` block in `anton.toml` adds one server. Its tools appear to the agent as `<name>__<tool>`.

To try the credential-free example, run Anton from the cloned repository (where `examples/notes_server.py` is) and enable:

```toml
[mcp_servers.notes]
transport = "stdio"
command = "python"
args = ["examples/notes_server.py"]
auto_approve_tools = ["list_notes"]
```

```sh
anton doctor
anton run "Create a note called priorities with three questions for planning my week"
```

`notes__list_notes` runs without asking; `notes__add_note` asks first.

A server from npm, and a remote one with a fixed token:

```toml
[mcp_servers.documents]
transport = "stdio"
command = "npx"
args = ["-y", "@modelcontextprotocol/server-filesystem", "/absolute/path/to/Documents"]

[mcp_servers.company]
transport = "http"
url = "https://your-server.example/mcp"
headers = { Authorization = "Bearer ${MCP_ACCESS_TOKEN}" }
```

- **Secrets.** `${NAME}` is filled from `.env` or your shell, and a server whose variable is missing is not started. A local server receives only `PATH`, `HOME` and what its `env` table lists.
- **Where servers run.** Local servers start in the folder that holds `anton.toml`, so relative paths in `args` resolve from there. Their log output goes to `.anton/logs/mcp-<name>.log`.
- **Failures.** A server that cannot start or be reached is reported and skipped. The run continues with the rest, and the agent is told which sources are missing.
- **Remote servers** use Streamable HTTP, with fixed headers or OAuth sign-in.

### Servers you sign in to (OAuth)

Hosted MCP servers usually ask you to sign in. Mark the server with `auth = "oauth"`:

```toml
[mcp_servers.hosted]
transport = "http"
url = "https://mcp.example.com/mcp"
auth = "oauth"
```

```sh
anton login hosted     # opens your browser; sign in and approve
anton doctor           # shows the server connected, with its tool count
anton logout hosted    # removes the stored sign-in
```

`anton login` discovers the server's authorization server, registers Anton as a client, and runs the authorization-code flow with PKCE. Your browser is sent back to a listener on `127.0.0.1`, which is only open while you sign in.

- **Where tokens live.** In your system keychain: the macOS Keychain, Windows Credential Manager, or the Secret Service on Linux. Nothing is written to the project folder. On a machine with no keychain, set `token_store = "file"` in `anton.toml` to use an owner-only file under `.anton/`.
- **Renewal.** An expired access token is renewed with its refresh token, with no browser, so scheduled runs keep working.
- **Unattended runs never open a browser.** If a server needs a fresh sign-in, it is skipped with the message to run `anton login <name>`, like any other server that cannot be reached.
- **Options.** `scope = "read write"` asks for specific scopes. `oauth_port` changes the local port for the redirect (8976 by default); sign in again after changing it, since the server registered the old address.

Review an MCP program before enabling it: a local server runs with your operating system permissions. Approval governs the calls Anton makes, not what a server does internally. A server's own read-only hints never grant permission; only your allowlist does.

## Teach a skill

Create `skills/<skill-name>/SKILL.md` next to `anton.toml`:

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
anton skills
anton run "Prep for Thursday's Northwind call" --skill meeting-prep
```

A skill of your own with the same name as a built-in one replaces it. Skills guide the model; their actions pass through the same validation and approval as everything else. Scripts and other files in a skill folder are not run or loaded. To add a native tool, register a `Tool` with a JSON Schema, an async handler that takes the arguments as one dict, and an approval policy (see `tools.py`).

## How it works

```text
task + session history + selected skill
                 ↓
        Anthropic Messages API  ←──────────────┐
                 ↓ tool calls                  │
     schema validation → approval              │ tool results
                 ↓                             │
   workspace tools / MCP server tools ─────────┘
                 ↓ no more tool calls
            final answer
```

| File | Owns |
|---|---|
| `agent.py` | The loop, the system prompt, stop handling, usage totals, history summarising |
| `tools.py` | The tool registry, validation, approval, and the six workspace tools |
| `mcp.py` | Connecting to servers, naming and registering their tools, flattening results |
| `auth.py` | OAuth sign-in for remote servers, the redirect listener, and token storage in the keychain |
| `skills.py` | Loading built-in and user skills |
| `cli.py` | Settings, `.env`, sessions, the trace, and the `init`, `doctor`, `login`, `logout`, `skills`, `run` and `chat` commands |

Design points:

- **Tool arguments stay one dict.** A handler receives the model's arguments as a single value, so nothing the model sends can change which tool runs. An allowlisted tool cannot be used to reach another tool on the same server.
- **Progress is saved after every step.** An interrupted run keeps what it did. A history that ends on tool calls with no results is repaired on the next run by appending "interrupted" results, so the record stays append-only.
- **Early stops are answers, not crashes.** A reply cut off at the output limit, a refusal or a full context each end the run with a plain explanation and a distinct exit status.
- **The prompt prefix is cached.** The system prompt carries the date at day precision and the tools are sent in a fixed order, so each step reuses the cached prefix of the one before.
- **Long sessions are summarised.** When a session's context passes `compact_at_tokens`, the history is replaced by a summary and the full transcript is kept beside it. `--compact` does it on demand.
- **MCP results are sent as text.** The model reads a tool's text output, not the protocol envelope around it.

## Settings

`anton.toml`, with paths relative to the file:

| Setting | Meaning |
|---|---|
| `model` | The model to use. The example uses `claude-sonnet-5-5`. |
| `workspace` | The only folder the built-in file tools can read or change |
| `skills_dir` | Your own skills |
| `max_steps` | Model turns per task, 1 to 100 |
| `max_tokens` | The longest single reply |
| `auto_approve_tools` | Tools that run without asking |
| `compact_at_tokens` | Summarise a session's history past this size |
| `token_store` | Where OAuth tokens are kept: `keychain` (the default) or `file` |
| `[pricing]` | Prices per million tokens, used only to print what a run cost |
| `[mcp_servers.*]` | One block per MCP server |

## Privacy and limits

Workspace text, the selected skill, the conversation history and tool results are sent to the model you configure. Sessions are plain text in `.anton/sessions/`, readable only by you and ignored by Git; delete a file to forget it. Keep secrets out of the workspace.

The workspace check stops path traversal, symlink escapes and hidden files for the built-in tools. It is not an operating system sandbox. There is no shell tool. Files over 5 MB are not opened, one read returns at most 100 KB, and a tool result is cut at 24,000 characters. A tool call times out after 60 seconds. Run one writer per session at a time.

Prompt-injection resistance is best effort: text in a document can try to steer the model. Approvals are the gate that holds, so allowlist only what you would let a stranger's document trigger.

## Development

```sh
pip install -e '.[dev]'
ruff check .
pytest -q
```

The tests drive the full loop with a scripted model: approvals, the allowlist, workspace escapes, early stops, saving and resuming, summarising, the command line, a real MCP server over stdio, including the check that a pre-approved tool cannot be redirected to another, and the OAuth sign-in, reuse, renewal and sign-out against a local authorization server. They need no API key. `anton doctor --live` is the check that uses yours.

A GitHub Actions workflow is in `ci/github-actions.yml`. To enable it, copy it to `.github/workflows/ci.yml`.

References: [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) and [Anthropic tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview).
