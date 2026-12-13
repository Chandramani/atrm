# Sources and actions

Web research, MCP servers, and Gmail, Calendar and Drive.

[Back to the README](../README.md)

## Web research

ATRM can answer a question from the public web with `web_research`. He does not browse himself. He hands one self-contained question to a separate model call that has web search and nothing else: none of your files, mail or memory, and no other tools. It searches, reads, and returns a report with its sources.

```text
$ atrm run "Who merged with Highspot in 2026, and when was it announced? Give sources."
  → web_research(question=Who acquired or merged with Highspot (sales enabl…)
    ✓ 3,467 chars · outside content
2 steps · 66,131 tokens in (3,742 from cache) · 2,589 out · $0.154
```

- **Only the question leaves.** It is a tool that can send, so it follows the same rule as any other: once a session holds both your private data and outside content, he asks before researching, and the prompt shows the question.
- **The report is outside content.** It is marked as such, and allowlisted actions ask again after it, as they do after reading mail.
- **Sources come with it.** The report lists the pages it drew on, and in the web interface they are links.
- **It is research by question.** He cannot open a page you name, log in to a site, or browse. For those, connect an MCP server that does.

A question typically costs two to three cents: the pages are read by a small model (`web_research_model`, Claude Haiku 5.5 by default), and most of the cost is Anthropic's charge per search. `web_research_max_searches` (3 by default) limits the searches per question, an empty `web_research_model` uses the main model, and `web_research = false` turns it off. The usage line counts the searches and prices the small model's tokens at its own rate.

## Connect sources and actions through MCP

Add a server in the web interface's Connections panel, or by hand: each `[mcp_servers.<name>]` block in `atrm.toml` adds one server. Its tools appear to the agent as `<name>__<tool>`.

To try the credential-free example, run ATRM from the cloned repository (where `examples/notes_server.py` is) and enable:

```toml
[mcp_servers.notes]
transport = "stdio"
command = "python"
args = ["examples/notes_server.py"]
read_only_tools = ["list_notes"]
local_only = true
```

```sh
atrm doctor
atrm run "Create a note called priorities with three questions for planning my week"
```

`notes__list_notes` only reads, so it never asks; `notes__add_note` asks first.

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
- **Where servers run.** Local servers start in the folder that holds `atrm.toml`, so relative paths in `args` resolve from there. Their log output goes to `.atrm/logs/mcp-<name>.log`.
- **Failures.** A server that cannot start or be reached is reported and skipped. The run continues with the rest, and the agent is told which sources are missing.
- **Remote servers** use Streamable HTTP, with fixed headers or OAuth sign-in.

### Restrict the tools a server exposes

`allowed_tools` is a per-server list of exact **remote** tool names, without the
connection prefix. For example, this exposes only the example server's reader:

```toml
[mcp_servers.notes]
transport = "stdio"
command = "python"
args = ["examples/notes_server.py"]
allowed_tools = ["list_notes"]
read_only_tools = ["list_notes"]
local_only = true
```

- Omit `allowed_tools` to keep the existing behavior: expose all discovered tools.
- Set `allowed_tools = []` to expose none. The server still starts and is contacted
  for discovery; this is not a way to prevent its startup code from running.
- Names match exactly. There is no wildcard matching. Newly discovered tools are
  excluded unless named. If a configured name is missing, that server is closed
  and skipped, with an error; ATRM does not silently substitute another tool.
- Invalid lists fail before a server starts or is contacted. Other configured
  servers can still connect.
- `read_only_tools` decides which exposed tools need no action approval.
  `auto_approve_tools` controls approval for exposed actions. Neither setting,
  `--approve`, nor `--yes` can expose a tool excluded by `allowed_tools`.
- In Connections, enable **Restrict which tools ATRM can use** and enter one name
  per line. Keeping that box checked with no names saves an empty restriction,
  rather than removing it. The Test button lists only the permitted tools.

This restricts calls through ATRM, not the server program's operating-system
permissions or what an allowed tool does internally. Review a server before
marking any of its tools read-only. Existing conversations apply saved connection
changes after their current task finishes, as with other connection settings.

### Structured results and failures

Text-only MCP replies keep their existing text form. When a reply carries
structured data or metadata, ATRM returns an envelope rather than discard either:

```json
{
  "text": "Some requested filters were not applied.",
  "is_error": false,
  "structured_content": {
    "items": [{"id": "example-123"}],
    "section_errors": {"filters": {"error_type": "filters_dropped"}},
    "pagination": {"next_offset": 25, "reason": "time_budget"}
  }
}
```

`structured_content` is the server's original data, including an empty object or
an SDK `result` wrapper. ATRM does not unwrap or merge it into its own envelope.
Provider `_meta` is retained separately when supplied, including namespaced error
codes and retry hints. A protocol failure sets `is_error` and adds a top-level
`error` message so the agent still records it as a failure. A nested data field
called `error` does not, by itself, turn a successful MCP reply into a failure.
Non-text blocks are not passed through; the envelope records their number as
`omitted_content`.

This preserves observations; it does not decide that partial results are complete,
validate a provider's claims, or automatically retry, sign in or follow a recovery
instruction. Structured data, metadata and error messages from outside remain
untrusted content. Normal quarantine, context budgets and scratchpad offloading
still apply after transport conversion; the parent model is not guaranteed to see
the original envelope unchanged when those protections transform the content.

### Servers you sign in to (OAuth)

Hosted MCP servers usually ask you to sign in. Mark the server with `auth = "oauth"`:

```toml
[mcp_servers.hosted]
transport = "http"
url = "https://mcp.example.com/mcp"
auth = "oauth"
```

```sh
atrm login hosted     # opens your browser; sign in and approve
atrm doctor           # shows the server connected, with its tool count
atrm logout hosted    # removes the stored sign-in
```

`atrm login` discovers the server's authorization server, registers ATRM as a client, and runs the authorization-code flow with PKCE. Your browser is sent back to a listener on `127.0.0.1`, which is only open while you sign in.

- **Where tokens live.** In your system keychain: the macOS Keychain, Windows Credential Manager, or the Secret Service on Linux. Nothing is written to the project folder. On a machine with no keychain, set `token_store = "file"` in `atrm.toml` to use an owner-only file under `.atrm/`.
- **Renewal.** An expired access token is renewed with its refresh token, with no browser, so scheduled runs keep working.
- **Unattended runs never open a browser.** If a server needs a fresh sign-in, it is skipped with the message to run `atrm login <name>`, like any other server that cannot be reached.
- **Options.** `scope = "read write"` asks for specific scopes. `oauth_port` changes the local port for the redirect (8976 by default); sign in again after changing it, since the server registered the old address.

Review an MCP program before enabling it: a local server runs with your operating system permissions. Approval governs the calls ATRM makes, not what a server does internally. A server's own read-only hints never grant permission; only your allowlist does.

## Google: reads and approved Calendar/Drive actions

ATRM reads Gmail, Google Calendar and Google Drive by default. You can opt in to Calendar and Drive writes. Gmail stays read-only.

```sh
atrm login google
atrm run "What meetings do I have tomorrow, and is there any unread mail from the people in them?"
atrm run "Find the latest pricing deck in Drive and summarise what changed"
```

| Tool | What it reads |
|---|---|
| `gmail_search` | Messages matching a Gmail search such as `from:priya newer_than:7d` or `is:unread`: sender, subject, date, snippet |
| `gmail_read`, `gmail_thread` | One message, or a whole conversation: headers, body text, attachment names |
| `calendar_events`, `calendar_list` | Events in a date range, in time order, with attendees and meeting links; your calendars |
| `drive_search` | Files by words in the name or content, or the most recently changed |
| `drive_read` | Docs and Slides as text, Sheets as CSV, text files and PDFs, in parts for long files |

These tools never ask for approval, since they only read, so they also work in scheduled runs and for sub-agents.

### Writes are separately enabled

Reads remain available without write permissions. To enable actions, use the Calendar/Drive
checkboxes under Connections → Google, then sign in again. From the command line:

```toml
[google]
credentials_file = "google_client.json"
services = ["gmail", "calendar", "drive"]
write_services = ["calendar", "drive"]
```

```sh
atrm login google
```

Calendar adds `calendar.events`; Drive adds `drive.file`, rather than unrestricted Drive
write permission. Existing read-only sign-ins do not gain write tools until you consent
again. Disabling the settings hides write tools and blocks writes immediately; sign in again
to replace the consent with narrower scopes. Unrequested broad scopes are refused.

| Tool | Action |
|---|---|
| `calendar_create` | Create a timed event with explicit timezone, attendees and notification choice |
| `calendar_update` | Edit an event with the exact version (`etag`) returned by a read |
| `calendar_cancel` | Cancel an event with a version check and explicit notifications |
| `drive_create` | Create a text, Markdown, CSV or JSON file, or a folder |
| `drive_update` | Replace the content/name of an app-accessible text file |
| `drive_trash` | Move an app-accessible file or folder to recoverable trash |
| `google_action_status` | Inspect the local record of an action without executing it |

Write tools use the existing approval, provenance, outside-content, and skill restrictions.
They ask before running unless you explicitly allowlist them. Research sub-agents cannot
use them. Drive writes are limited to files created or explicitly made accessible to this
OAuth app by Google; general read permission does not grant general write access. Native
Google Docs/Sheets/Slides editing and file sharing are not included in this first version.

Action IDs and outcomes are stored in `.atrm/google-actions.sqlite` (private local state).
Reuse an action ID after an error. Creates persist their resource identity before sending;
a later invocation looks up that resource after an uncertain outcome. A missing resource
requires review rather than a blind retry. Uncertain edits/cancellations are not replayed.
The same exact arguments under a fresh ID are blocked for 24 hours; deliberate identical
new actions need review of the existing record. This is exact-argument protection, not
semantic duplicate detection across differently worded requests.

**Limits:** Calendar edits use `If-Match` to avoid overwriting a changed event. Drive content
replacement currently has no version precondition and is unsuitable for concurrently edited
files. Folder rules are checked before writes but cannot lock external parent changes.
Calendar invitations and inherited Drive folder access are external effects: review the
attendee list and destination. No actual cloud writes are made by the test suite.

See [Google action recovery](google-actions.md) for recovery states and API contracts.

### Set it up once

Google requires you to use your own OAuth client, so the access is to your project and no one else's.

1. In the [Google Cloud console](https://console.cloud.google.com/), create a project.
2. Under **APIs & Services → Library**, enable the **Gmail API**, the **Google Calendar API** and the **Google Drive API**.
3. Under **APIs & Services → OAuth consent screen**, set the app up. Choose **Internal** if this is a Google Workspace account you administer; otherwise choose **External** and add your own address as a test user.
4. Under **APIs & Services → Credentials**, create an **OAuth client ID** of type **Desktop app**, and download its JSON file.
5. In the web interface, open **Connections → Connect Google**, choose the file, tick the services you want and press **Save and sign in**. That is all; steps 5 and 6 below are the same thing from the command line: save the file next to `atrm.toml` as `google_client.json`, and add to `atrm.toml`:

   ```toml
   [google]
   credentials_file = "google_client.json"
   services = ["gmail", "calendar", "drive"]   # leave out what you do not want
   ```

6. Sign in. Your browser opens Google's consent page. The default configuration requests read access; opted-in writes add their corresponding permissions:

   ```sh
   atrm login google
   atrm doctor          # shows: ok   google     signed in, read-only: gmail, calendar, drive
   ```

- **Where the sign-in lives.** The tokens go in your system keychain and are renewed without a browser. `atrm logout google` revokes the access at Google and removes them.
- **Seven-day expiry in testing.** For an External app left in "Testing", Google expires the sign-in after seven days. Publish the app (it stays unverified, which is fine for your own use) or use Internal to avoid signing in weekly.
- **Unattended runs never open a browser.** If the sign-in has lapsed, the run continues without Google and says so.
- **Fewer services.** Unticking a permission on Google's page, or leaving a service out of `services`, simply leaves those tools out.

What ATRM reads from Google is sent to the model, like any other tool result. Mail and documents can contain text written to steer an AI. Everything read from Google is marked as outside content, and once any has been read the tools you allowlisted ask again. See [Outside content and prompt injection](safety.md#outside-content-and-prompt-injection).

## Discuss access needs in chat

Use **Connections → Discuss connection needs in chat** for read-only inspection of
local configuration and cached capability metadata. ATRM can explain minimum
relevant access while distinguishing registration from verified authorization.
It cannot sign in, probe or change permissions through that skill. See
[Connection guidance through chat](connection-guidance-chat.md).
