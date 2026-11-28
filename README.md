# Son of Anton

Your personal agent: give it a task, connect your sources, and let it work through the steps using an LLM, tools, and reusable skills.

**Status:** working CLI foundation. Bring an Anthropic API key and your own MCP servers. No hosted service or preconnected accounts are included.

## Start in five minutes

Requires Python 3.11 or newer.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
cp anton.example.toml anton.toml
export ANTHROPIC_API_KEY='your-key'
anton skills
anton run "List my workspace files and summarize the notes"
anton run "Prepare today's brief" --skill daily-brief --session daily
anton chat --session personal
```

Put your notes in `workspace/`. Set `model` in `anton.toml` to a model available in your Anthropic account. `/exit` ends a chat. Use a new `--session` name for a fresh conversation. Settings and workspace paths resolve relative to the configuration file; launch local MCP programs from the repository root as shown in the example.

## What it does

- Runs a bounded LLM → tool → observation loop until the task finishes or reaches its step limit.
- Discovers tools from multiple MCP servers over stdio or Streamable HTTP, with namespaced tool names.
- Reads local files and creates or updates files inside a configured workspace.
- Loads `SKILL.md` workflows, selects one with `--skill`, or lets the model read available skills on demand.
- Remembers conversation history and tool results across CLI runs.
- Validates tool arguments, enforces timeouts, and returns execution failures to the model.
- Asks for approval before file writes and MCP calls, except tools explicitly allowlisted in configuration.

## Connect sources and actions through MCP

Enable the `notes` block in `anton.toml` to try the included credential-free server:

```toml
[mcp_servers.notes]
transport = "stdio"
command = "python"
args = ["examples/notes_server.py"]
auto_approve_tools = ["list_notes"]
```

Then run:

```sh
anton run "Create a note called priorities with three questions for planning my week"
```

Anton discovers `notes__list_notes` and `notes__add_note`. The latter requires approval. Other services—GitHub, Slack, calendars, Drive, databases—can be connected using their MCP servers and the credentials those servers require. They are not built-in integrations.

Remote example:

```toml
[mcp_servers.company]
transport = "http"
url = "https://your-server.example/mcp"
headers = { Authorization = "Bearer ${MCP_ACCESS_TOKEN}" }
auto_approve_tools = []
```

Export `MCP_ACCESS_TOKEN` before starting. Environment references fail if missing. Local server secrets go in the `env` table; only PATH, HOME, SYSTEMROOT and explicitly configured variables are passed to subprocesses. OAuth login flows and legacy SSE are not implemented.

Review MCP programs before enabling them: stdio servers execute as local programs with your operating system permissions. Approval governs calls made by Anton, not arbitrary behavior inside a server. Server read-only annotations do not grant permission. Only allowlist specific tools whose behavior you trust. Noninteractive execution denies actions requiring approval.

## Teach a skill

Create `skills/<skill-name>/SKILL.md`:

```markdown
---
name: weekly-review
description: Review notes and prepare next week's priorities.
---
1. Read the relevant notes using available tools.
2. Summarize completed work, blockers, and open commitments.
3. Propose three priorities and cite the source files.
4. Save weekly-review.md after approval.
```

```sh
anton run "Review this week" --skill weekly-review
```

Skills guide the model; actions still pass through the same tool validation and approval rules. Skill scripts and auxiliary files are not automatically executed or loaded. Install only skills you have reviewed. To add a native integration, register a `Tool` with a JSON Schema, an async handler, and an approval policy (see `tools.py`).

## Architecture

```text
CLI task + session + selected skill
                 ↓
         Anthropic Messages API
                 ↓ tool calls
       Schema validation → approval
                 ↓
     Workspace tools / MCP server tools
                 ↓ tool results
       Next LLM step → final response
```

`agent.py` owns orchestration, `tools.py` owns validation and local actions, `mcp.py` owns connections and discovery, `skills.py` loads workflows, and `cli.py` wires configuration and sessions. The provider currently uses Anthropic; the agent accepts an injected client with the Messages API interface for testing or adapters.

## Privacy and limits

Workspace text, selected skills, conversation history and tool results are sent to the configured LLM. Sessions are plaintext in `.anton/sessions/`, excluded from Git; delete a session file to forget it. Do not store secrets in workspace files. The workspace path check prevents traversal and symlink escapes for built-in tools, but is not an operating system sandbox or protection against concurrent filesystem modification. MCP servers have their own access controls. Prompt-injection resistance is best effort; approvals are the enforceable action gate. There is no unrestricted shell tool.

The runtime has a configurable step limit (1–100), a 60-second tool timeout, bounded local file reads/writes, and truncated tool output. Conversation context is not automatically compacted; start a new session when history becomes too large. Session writes happen after a completed run; an interrupted run may have performed actions without saving its transcript. Do not run simultaneous writers against the same session. Durable scheduling, an HTTP API, a UI, multiple provider adapters, and resumable action journals are future extensions.

## Development

```sh
pip install -e '.[dev]'
ruff check .
pytest -q
```

Tests include the complete agent action cycle with a fake LLM, approval denial, workspace escape protection, skill parsing, step limits, and an actual stdio MCP server. They require no LLM credentials. Live LLM calls and third-party service integrations need separate credentials and are not exercised by the test suite.

A GitHub Actions template is included in `ci/github-actions.yml`. To enable it, copy it to `.github/workflows/ci.yml` and push using a GitHub login with workflow permissions.

Protocol references: [MCP Python SDK v1](https://github.com/modelcontextprotocol/python-sdk/tree/v1.x) and [Anthropic tool handling](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls).
