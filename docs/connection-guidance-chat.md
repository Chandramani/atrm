# Connection guidance through chat

Open **Connections → Discuss connection needs in chat**. This selects the
`connection-guide` skill and returns to the conversation without sending a message.
Describe the task, for example “What access would you need to prepare a meeting
brief from my calendar and linked notes?” The scoped skill can inspect and explain;
it has no login, provider-read, probe, settings-write or permission-grant tool.

Chat itself uses the configured model. This implementation was verified with fake
responses and authored metadata only. Normal session startup can still initialize
already configured sources under ATRM's existing behavior; the inspection tools do
not initiate or refresh those connections. No automatic interactive sign-in is added.

## What inspection establishes

`connections_inspect` uses the Connections backend's metadata formatter over an
explicit safe projection of configuration, plus the current registry and cached
MCP connection metadata. It does not call `/api/google`, inspect a keychain/token
store, read OAuth client files, run a local MCP command, probe a remote server or
look up provider records. Returned data excludes credential/header values, URLs,
commands, arguments, environment values and arbitrary prior failure text.

The report separates:

- **Configured:** requested Google read services/write services and MCP policy.
- **Registered:** tools present in this session, with declared approval/network/
  private-result flags and current skill scope. A tool may exist outside the
  current task's scope; registration is not admission or account authorization.
- **Cached connection state:** metadata from initial/current session setup,
  including a prior failed state. It is not a fresh availability check.
- **Verified access:** explicitly false. Sign-in status is not inspected.

A configured read-only or trusted MCP label is a host policy declaration, not
proof that a remote implementation has no effects. Empty exact tool allowlists
admit none; missing allowlists do not imply least privilege. The report never
interprets a timeout, missing registration or prior failure as definitive proof of
expired credentials or missing account permissions.

## Minimum relevant access

`connections_guide` takes explicit capability choices, not arbitrary endpoints or
credential data. Supported choices are Gmail/Calendar/Drive reads, Calendar/Drive
writes, and exact tool names for a configured MCP server. The agent should ask
about ambiguous tasks rather than infer a broader scope.

For Gmail alerts, suggest Gmail read service and no write service. For a calendar
and linked-document brief, suggest Calendar and Drive reads, not Gmail or writes
unless separately needed. Required OAuth scopes come from this backend's existing
scope constants. Write capabilities include the backend's read scope plus its
specific write scope; Drive file write access is not general Drive editing or
native Docs/Sheets/Slides editing/sharing. Unsupported operations are not enabled
by merely requesting broader permissions.

Guidance reports currently configured broader services alongside the minimum for
the request. Existing granted access is not narrowed automatically. Label/query,
document/folder and tool restrictions remain separate from OAuth consent. For
MCP, requested tools are checked against the configured exact allowlist and cached
registrations, without dynamic discovery. Unknown tools or unavailable providers
need direct review, not a fabricated connector or a wildcard allowlist.

## Direct controls stay direct

The chat card opens the existing Connections screen. It does not sign in, test,
save, disconnect or change scopes. You still review client setup, selected
services, exact admitted tools and consent through the existing controls. Never
paste passwords, tokens, OAuth client JSON contents or browser cookies into chat.
Any future external write still needs its exact payload and applicable host
approval/grant checks; this inspection grants no authority.

The new tools are excluded from delegated workers. They introduce no persistent
settings, provider session or account changes. They return local descriptive data,
marked private/untrusted, rather than installing instructions or promoting memory.

## Verification limits

Offline tests check redaction, configuration immutability, missing/registered/
cached-failed states, minimum scope selection, empty/blocked MCP allowlists and an
actual Agent loop with scripted proposals. Credential/client/network constructors
and provider handlers are forbidden or mocked. Browser fixtures check guidance,
unverified status, existing manual sign-in controls and zero automatic API calls.
These checks do not establish live model interpretation quality, current token
validity, provider coverage, remote safety or least-privilege certification. All
historical evaluation results remain unchanged.
