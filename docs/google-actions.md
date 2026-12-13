# Calendar and Drive actions

For the chat-led path, exact approval cards and recovery boundaries, see
[Agent-led Calendar and Drive actions](agent-led-actions.md).

## Enable writes

In Connections → Google, tick Calendar actions and/or Drive actions, save, and
complete the new Google consent. Or add `write_services = ["calendar", "drive"]`
to the existing `[google]` configuration and run `atrm login google`.

This implementation does not change your local configuration automatically.
Old read-only tokens remain read-only. Gmail sending, native Docs/Sheets/Slides
editing, permanent deletion and file sharing are not implemented.

Calendar requests `calendar.events` alongside existing calendar read access.
Drive requests `drive.file` alongside read access; it can modify files created
by or explicitly opened for this OAuth app, not every file it can read. Google
may require a file picker grant for existing files or parent folders. General
Drive write scope is intentionally not requested.

## Action contract

Every mutation passes the existing Registry approval and outside-content checks.
An `action_id` binds operation, arguments and Google sign-in in a private SQLite
ledger. The agent-led facade generates this ID internally and reuses it after errors.
Legacy raw callers must supply and reuse their own ID. Changed arguments under an existing
ID are rejected. A fresh ID with exactly the same arguments as a non-rejected
action is refused for 24 hours. Different wording is not semantically deduplicated.

States:

- `prepared`: recorded, no worker has claimed it.
- `executing`: a worker owns a two-minute lease.
- `succeeded`: a provider result or resource lookup confirms the effect.
- `rejected`: the initial request received a definitive client error.
- `unknown`: the request may have taken effect, or a worker lease expired.
- `needs_review`: resource lookup could not establish the outcome.

Calendar creates persist a UUID-derived event ID before sending the request.
Drive creates obtain and persist a generated Drive ID before upload. Both add
action markers and a payload fingerprint to provider metadata. Recovery verifies
the expected ID and markers; it does not select an event or file by name alone.

An uncertain create can be investigated by invoking the same tool with the same
arguments and ID. It performs a lookup, not a second create. Missing, deleted,
unreadable or conflicting resources require review. There is no background retry
worker. A worker crash can require waiting for its lease to expire before lookup.

Uncertain updates and cancellations remain unknown and are never automatically
replayed. Inspect the target through read tools and resolve the outcome manually.
Do not edit ledger rows to force retries without checking external state.

## Concurrency and permissions

Calendar update and cancellation require the exact `etag` returned in an event
read and send it as `If-Match`. A 412 response rejects the stale operation rather
than overwriting another change. Optional description/location fields are preserved
when omitted from updates. Attendees are an explicit complete replacement list.

Drive text replacement does not currently use a version precondition. Use it for
files controlled by ATRM, not concurrently edited collaborative documents. Drive
folder restrictions are verified before a write, but external folder moves can
race that check. Drive trashing a folder also affects its contents and remains
subject to the approval boundary.

Turning off write settings immediately prevents more write requests. The existing
Google consent is revoked by disconnecting; signing in again replaces requested
permissions. Resource lookups can still observe the result of earlier writes.

Changing the Google refresh-token identity prevents reusing old action IDs under
another sign-in. This is conservative across token rotation: inspect prior external
state before starting a replacement action. Payloads and outcomes in the ledger
may contain private event/file content; protect and retain this local state accordingly.

## Interrupted runs

If a run stops while a Google write is in progress, the [run journal](run-recovery.md) reports the
call's outcome as unknown together with what this action store says for its `action_id`. The action
store stays the only record of Google effects. Retrying with the same `action_id` is decided by this
store; a Google write with a new `action_id` is refused while an earlier Google write in the same
session is `executing`, `unknown` or `needs_review` here, until it is inspected and released with
`atrm recovery resolve`. Inspect with `google_action_status`. The chat-led `google_action_execute` never retries
an uncertain action; request `google_action_check` for a separate read-only create
lookup. Read-only reconciliation remains available while uncertain writes block new
effects. Existing per-action grants are enforced even when global strict mode is off.

## Verified behavior

Mocked tests cover approval denial, explicit scopes, lost responses after commit,
resource lookup after restart, changed payloads, duplicate IDs, version conflicts,
folder restrictions, expired worker leases, account binding and blocked Gmail writes.
The tests create no real events, files or notifications. Real-provider end-to-end
validation and operational recovery review remain necessary before relying on this
for consequential unattended actions.

## Provider references

- [Calendar event IDs and invitation behavior](https://developers.google.com/workspace/calendar/api/guides/create-events)
- [Calendar conditional modification](https://developers.google.com/workspace/calendar/api/guides/version-resources)
- [Drive pre-generated IDs and retry behavior](https://developers.google.com/workspace/drive/api/guides/manage-uploads)

Drive's pre-generated IDs cannot be used for native Google Workspace file creation
(except supported folder/drive-sdk types). This is why this version creates ordinary
text files and folders rather than claiming safe conversion to native Google Docs.
