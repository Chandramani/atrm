# ATRM — Assistant to the Regional Manager

A personal agent that runs on your machine. Give it a task and a folder of your notes and documents; it works through the steps with an LLM, the tools you allow, and reusable skills, and it asks before it changes anything. It remembers what you tell it across sessions, keeps its own context small, can hand research to sub-agents, and can read Gmail, Calendar and Drive. You can separately enable approved Calendar and Drive actions; Gmail stays read-only.

It is about 4,800 lines of Python with a command line, and a web interface of about 1,500 lines of React. You bring an API key for Anthropic, OpenAI or Gemini, or use Claude Code or Codex if you are already signed in to one. Other sources and actions plug in through MCP servers.

![A new chat in the web interface: conversations in a sidebar and four things to try](docs/web-ui-home.jpg)

*Interface screenshot from before the ATRM rename.*

Previously named **Son of Anton**. See the [rename and upgrade notes](docs/rename-to-atrm.md) for existing installations and historical evaluation provenance.

## Job search: offline workflow

Prepare a career profile, import saved source observations, deduplicate vacancies,
explain literal evidence matches and keep a local application pipeline. Try the
authored demonstration without a model key or account connection:

```sh
atrm jobs demo --directory /tmp/atrm-job-demo
```

[Job-search walkthrough and boundaries](docs/job-search.md). The additional
[collection layer](docs/job-collection.md) has Himalayas JSON API and scoped Gmail
adapters with plan-only defaults and explicit live activation. Tests use mocks;
no live source or account has been connected. LinkedIn browser/MCP integration
and additional providers remain separate work.

## Start in five minutes

Requires Python 3.11 or newer.

```sh
git clone https://github.com/Chandramani/atrm.git
cd atrm
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'

mkdir ~/atrm-workspace && cd ~/atrm-workspace      # any folder you like
atrm init                       # writes atrm.toml, .env and workspace/notes/sample.md
```

The command is `atrm`. The previous `anton` and `soa` commands remain compatibility aliases.

No API key? If Claude Code or Codex is installed and signed in, run `atrm init --engine claude-code` (or `--engine codex`) instead and skip the key: see [using Claude Code or Codex](docs/reference.md#without-an-api-key-claude-code-or-codex).

Put your key in `.env` (`ANTHROPIC_API_KEY=...`), then check the setup. To use OpenAI or Gemini instead, see [model providers](docs/reference.md#model-providers). `--live` makes one small call to the model:

```sh
atrm doctor --live
```

It reports each part of the setup, in this form:

```text
ok   config     /Users/you/atrm-workspace/atrm.toml
ok   key        found
ok   workspace  /Users/you/atrm-workspace/workspace (1 files)
ok   skills     4 built in, 0 of your own
ok   model      claude-sonnet-5-5 answered 'ready' in 1.4s
```

Now give it something to do:

```sh
atrm run "What do I have coming up this week?"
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

The steps and the usage line go to stderr and the answer to stdout, so `atrm run "..." > answer.md` saves only the answer. `--quiet` hides the steps.

Prefer a browser? `pip install -e '.[dev,ui]'`, build the page once as described in [the web interface](docs/web-interface.md), and run `atrm ui`.

## Three things to use it for

Put your own notes, documents and PDFs in `workspace/`. Daily brief, weekly review and folder research are built in. The optional job-search skill is described below.

[Automatic workflow routing](docs/skill-routing.md) selects a bundled skill for clear requests and asks when intent overlaps or is underspecified. The chat shows the selected workflow and a manual override, including general-assistant mode. `--skill NAME` pins a CLI workflow; `--no-skill` explicitly disables routing. Routing preserves existing tool scopes and approvals.

**A daily brief.** Reads your notes, finds what is due or scheduled, and saves `briefs/YYYY-MM-DD.md`.

```sh
atrm run "Prepare today's brief" --skill daily-brief --session daily
```

**A weekly review.** Reads the last seven days of notes and briefs, sorts them into done, in progress, blocked and dropped, and proposes three priorities.

```sh
atrm run "Review this week" --skill weekly-review --session weekly
```

**Questions over a folder of documents.** Searches first, reads the passages that match, and answers with the file and line each point came from. Works on text, Markdown and PDF.

```sh
atrm run "What notice period do our vendor contracts require?" --skill research-folder
```

For a back-and-forth conversation, use `atrm chat --session personal`. `/exit` ends it. A session remembers earlier turns; `--new` starts it afresh and keeps the old transcript.

## What he can do

| | |
|---|---|
| **Work in a browser** | Conversations in a sidebar, each tool call drawn as a card, approvals in the conversation, results drawn as tables and charts. [The web interface](docs/web-interface.md) |
| **Ask before acting** | Anything that changes or sends something needs your yes. Reading never asks. [Approvals](docs/safety.md) |
| **Resist prompt injection** | Mail, shared documents and web pages are marked as outside content, read by a model with no tools, and suspend your allowlists. [Outside content](docs/safety.md#outside-content-and-prompt-injection) |
| **Read Gmail, Calendar and Drive** | Read-only by default, connected from the page. Calendar and Drive actions are opt-in; Gmail stays read-only. [Google](docs/connections.md#google-reads-and-approved-calendardrive-actions) |
| **Use other tools through MCP** | Local programs or remote servers, with sign-in, added in the page or in `atrm.toml`. [MCP](docs/connections.md#connect-sources-and-actions-through-mcp) |
| **Research on the web** | A question answered from public pages by a separate call that sees none of your data, with sources. [Web research](docs/connections.md#web-research) |
| **Remember** | Preferences and facts you approve are kept across sessions. [Memory](docs/memory-and-context.md) |
| **Stay within budget** | Large results are set aside, long conversations are summarised, and the cost of each run is printed. [Context](docs/memory-and-context.md#keeping-the-context-small) |
| **Hand off research** | Sub-agents with their own context and read-only tools. [Sub-agents](docs/memory-and-context.md#sub-agents) |
| **Learn a workflow** | A skill is a set of steps and the tools it may use, written in the page or as a Markdown file. [Skills](docs/memory-and-context.md#teach-a-skill) |
| **Run on a schedule** | Unattended runs refuse anything that would need a yes. [Reference](docs/reference.md#run-it-on-a-schedule) |

![The web interface asking for approval after reading a file from an outside folder](docs/web-ui.jpg)

## Where your data goes

It runs on your machine. Sessions, memory and working files are plain files under `.atrm/` in your working folder, and sign-in tokens go in your system keychain. What he reads is sent to the model you configure, and nowhere else. Details and limits are in [privacy and limits](docs/safety.md#privacy-and-limits).

## More

- [Every setting](docs/reference.md#settings) and [how the code is organised](docs/reference.md#how-it-works)
- [Development and tests](docs/reference.md#development)
- [Recovery for Calendar and Drive actions](docs/google-actions.md)
- [Interrupted runs and tool-call recovery](docs/run-recovery.md)
- [Request budgets and durable sub-agent jobs](docs/request-budget.md)

## Meeting-brief quality evaluation development

The [quality task set and rubric](evals/meeting_review/quality/README.md) add twenty
synthetic development cases for the same meeting review assistant. Offline checks
separate valid citations and operational scope from semantic support, useful
coverage, focused clarification and readable discussion points. Reviewer judgments
are required for a semantic quality score; scorer-test labels are not agent results.
A [ten-episode live development pilot](evals/meeting_review/quality/results/pilot-20261204/README.md)
is recorded; semantic review remains pending. No new reserved set is claimed.

MIT licensed.

### Memory, exact action grants and local runtime contracts

Memory now supports provenance, generations, expiry and current prompt views; see
[Memory and context](docs/memory-and-context.md). Opt-in exact Google action approvals and
revocation are described in [Action grants](docs/action-grants.md).
[Local operations](docs/local-operations.md) covers offline runtime contracts, receipt diagnosis,
pause/resume and explicitly reviewed bounded loop profiles. All evaluation providers are scripted;
no credentials or paid provider calls are needed for `atrm ops eval`.
