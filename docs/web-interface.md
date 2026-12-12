# The web interface

What `atrm ui` shows and how it is built.

[Back to the README](../README.md)

## Web interface

`atrm ui` opens ATRM in your browser: the same agent, sessions, memory and safeguards as the command line, with each tool call drawn as what it is.

![A new chat in the web interface: conversations in a sidebar and four things to try](web-ui-home.jpg)

*Screenshots on this page predate the ATRM rename.*

```sh
pip install -e '.[dev,ui]'
cd web && OPENUI_TELEMETRY_DISABLED=1 npm install && npm run build && cd ..     # once, and after changing the interface
cd ~/atrm-workspace && atrm ui
```

`OPENUI_TELEMETRY_DISABLED=1` turns off the usage report OpenUI's package otherwise sends when it is installed.

- **A familiar layout.** Your conversations sit in a sidebar, grouped by how recent they are, with search and a New chat button. Hover over one to pin it to the top, rename it or delete it. A new chat opens with four things to try. Memory, Connections, Activity and Settings open from the foot of the sidebar, and the bar above the conversation shows whether the session has read outside content, what it has used and the model. It is light by default, with dark in Settings.
- **Tool calls as cards.** A file read shows the file, a search groups its matches by file, Gmail results look like an inbox, calendar results like an agenda, a memory save shows what was saved, and a sub-agent's steps sit indented under its brief, whose card says which step it is on while it works. Content from outside is badged, and quarantined content shows the reader's summary with anything it tried to instruct called out.
- **Approvals in the conversation.** An action that needs a yes or no appears as a card with its arguments and the reasons for asking, including where each address or link came from. Approve, allow for the session, or deny, and the task carries on.
- **Results drawn, not just written.** When an answer has structure, such as a comparison, a brief or a table of findings, he draws it: a header, a table, a chart, follow-up suggestions. He writes the view in [OpenUI Lang](https://www.openui.com), a compact language for interfaces, and the page renders it from OpenUI's fixed component library. Short answers stay as text.
- **Google connected from the page.** Connections has a Google card: choose the OAuth client file you downloaded from Google Cloud, sign in through your browser, and disconnect when you want, which also revokes the access at Google. A new chat points to it until Google is connected.
- **Skills you use and write in the page.** The Skills panel lists the built-in skills and your own. Use one for the next thing you ask, write a new one, or customise a built-in one. They are the same files the command line reads. The **+** button beside the message box, or typing `/` in it, also picks a skill and shows what is connected.
- **A stop button that stops the work.** While he is working, the send button becomes Stop. Pressing it ends the task on your machine, not just the page's view of it: the model call in progress is cut off, and so are any tool, sub-agents or pending approval. Steps already finished are kept, the conversation notes that it was stopped, and your next message carries on from there.
- **The provider and model chosen in the page.** Settings has a Model section: pick Anthropic, OpenAI or Gemini, name the model, and paste a key if that provider has none yet. The key goes to the private `.env` file and is never shown again. The model's name in the header opens it.
- **Connections you manage in the page.** Add an MCP server by address or as a local program, test it, tick which of its tools only read, sign in through your browser if it needs it, and remove it. Saving writes to `atrm.toml` (keeping its comments) and applies to the open conversation from your next message. A token you type is kept in the private `.env` file, never in the settings.
- **Conversations that stay.** The page returns to the conversation you were in after a reload or a restart, lists your past conversations, and reopens any of them with its tool cards and drawn views. Each is a session file under `.atrm/sessions/`, so `atrm chat --session ui-<id>` continues one from the terminal. Deleting a conversation removes its transcript, scratchpad and quarantined originals. Names and pins are kept in `.atrm/conversations.json`.

![The web interface asking for approval after reading a file from an outside folder](web-ui.jpg)

![A contract comparison drawn as a table and chart](web-ui-present.jpg)

It is built on three open-source pieces. The agent speaks [AG-UI](https://docs.ag-ui.com), an open protocol for streaming an agent's text, tool calls, state and pauses to an interface: `server.py` is a small AG-UI endpoint, and an approval is an AG-UI interrupt that ends the run until your answer starts the next one. The page is a React app built with [CopilotKit](https://docs.copilotkit.ai), which renders the chat and hands each tool call to the components in `web/src/cards.tsx`. Drawn results use [OpenUI](https://www.openui.com): he calls a `present` tool whose argument is an OpenUI Lang program, and OpenUI's renderer draws it.

![Adding an MCP server in the Connections panel](web-ui-connections.jpg)

What he draws is limited on purpose:

- **It shows; it does not act.** A drawn view comes from a fixed set of components, not from code he writes. A button in it can only suggest a next question, which is then sent as an ordinary message and passes the same approvals as anything you type. Approval prompts are never drawn by him.
- **Its controls are switched off after outside content.** Once the session has read mail, a shared document or another outside source, a drawn view is for reading only, since what it shows may have been shaped by that content.
- **The page loads nothing from anywhere else.** A content security policy limits it to its own server, so an image or address named in an answer or a drawn view cannot make your browser fetch it. That closes a way for data to leave without anyone clicking anything.

The drawing language is a reference of about 10,000 tokens. It is not in his prompt: he fetches it with a `drawing_guide` tool the first time he decides to draw in a conversation, so a conversation that only talks never pays for it. `present_results = false` turns drawing off. `npm run prompt` in `web/` regenerates the reference after changing the component library in `web/src/library.ts`.

The server listens on your machine only, and every request must carry a token it issues at start-up and writes only into the page it serves, so another site open in your browser cannot drive the agent. The page connects straight to the local agent using CopilotKit's option for local use. To offer it to other people over a network, put the agent behind CopilotKit's runtime and add sign-in.

## Workspace controls

The sidebar includes dedicated pages for job search, memory, exact action approvals,
recovery and budgets, and runtime controls. These call authenticated, allowlisted local
APIs; they do not construct shell commands or delegate host approvals to the model.

- **Job search:** inspect the profile and pipeline, set a profile or import a snapshot
  from a workspace file, limit shortlists, export with verification, recheck receipts,
  change stages, preview/execute collection plans and inspect resumable checkpoints.
  Live source requests require the explicit checkbox. No application or outreach is sent.
- **Memory:** inspect active records and provenance, add facts/procedures/episodes,
  correct or forget a record, and inspect topic history. Fact expiry is optional.
  Task records are on their own tab, and replaced or forgotten records can be shown.
- **Action approvals:** inspect exact recorded payloads and grant versions, approve or
  revoke that version, and reconcile uncertain creates through provider reads only.
  A grant does not execute the write; revocation cannot undo an admitted effect.
- **Recovery & budgets:** inspect uncertain calls, retained budget summaries and child
  receipts. Releasing a call requires its exact binding and an explicit confirmation;
  its outcome stays unknown. Retrying a delegated job explicitly permits another
  model attempt with its normal durable budget and charges.
- **Runtime controls:** inspect diagnostics, pause/resume new admissions, run offline
  contracts, and prepare/evaluate/review/activate/rollback bounded step profiles.
  A passing scripted contract set is not evidence of live-model quality.
- **Activity:** the record of every action that could change or send something, with
  its arguments and decision. Filter by what ran and what did not, and search it.
- **Settings:** one page with tabs.
  - *Engine & model:* Claude Code, Codex or a provider API key, and the model.
  - *Limits & safeguards:* steps per task, reply length, when history is summarised,
    memory, web research, sub-agents, generated views, revision requirements, exact
    Google grants and request budgets. The approval rules (`auto_approve_tools`,
    `allow_after_untrusted` and the outside-content settings) are shown but can only be
    changed in `atrm.toml`, so nothing the page loads can loosen them.
  - *Setup check:* the checks `atrm doctor` runs, with a button for the one small
    model call that `--live` makes.
  - *This session:* the conversation's session, connected servers, and each tool with
    whether it asks first.
  Settings preserve comments and refresh idle sessions. A busy conversation adopts
  them when its task finishes. A request budget is a local guard, not a
  provider-enforced billing limit.

The **⋯** menu in the header belongs to the open conversation. *What is sent to the
model* is `atrm context` for the next message: the system prompt's sections, the tools
offered and the size of the history, without calling the model. *Summarise this
conversation* is `--compact`: the history is replaced by a summary and the full
transcript stays on disk. The sidebar flags interrupted calls waiting under Recovery,
and the header says when new work is paused.

Receipts can be downloaded explicitly as JSON. Errors, unknown outcomes, missing
accounting and unsupported states remain visible; a completed HTTP request is not
presented as proof of an external effect. The existing token/origin protections apply
to every new API. No credentials are returned by these controls.

## UI dependencies

CopilotKit is the main UI framework for AG-UI conversations, streaming, tool cards and
approval interrupts. Workspace pages use ordinary React and shared styles. OpenUI is
retained only as the lazily loaded renderer for the existing `present` tool's generated
tables, charts and other structured views. It does not own navigation, settings or
host approvals. Removing it would require replacing the existing generated-view
language and component library; this update preserves that capability and protocol.
Unused direct headless/state/schema dependencies have been removed. Some remain
transitive dependencies of the two libraries.
