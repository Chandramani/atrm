# Agent-led Calendar and Drive actions

## Implemented path

Select the bundled `google-actions` skill, or ask ATRM to prepare an action with
that skill. Describe the intended event or file in ordinary language. The agent
uses existing Calendar/Drive read tools to resolve references and should clarify
ambiguous destinations before preparing anything. Internal action IDs are generated
by the host, not entered by the user or invented by the model.

1. `google_actions` inspects local saved actions and available operation schemas.
2. `google_action_plan` validates the existing write schema, generates/reuses an
   exact action identity and records a requested grant. This makes no Google call.
3. `google_action_execute` presents the complete saved effect for approval. The
   review pins operation, payload, grant version and decision. After approval,
   it records the grant and dispatches through the original provider handler.
4. A lost reply stays unknown. Repeating execute does not retry or make a lookup.
   When the user requests investigation, `google_action_check` uses the existing
   read-only create reconciliation handler. Updates/cancellations/trash still
   require manual inspection; they are never automatically replayed.

The UI shows complete content, destinations, Calendar attendee replacement and
notification choices, plus overwrite/cancellation/trash warnings. Exact IDs,
etags and payloads remain available in expandable details. It does not fabricate
friendly destination names where the backend only knows an identifier. Verify
the intended connected account in Connections.

The Actions panel remains available for inspection and versioned approval or
revocation. Selecting a record fills its identity and version internally. Direct
approval records a grant only; it does not dispatch a provider write. Revocation
blocks new admissions, not effects already admitted. No automatic sign-in occurs.

## Backend reuse and audit fixes

The facade uses the existing ActionStore, workspace binding, versioned grants,
operation schemas, provider handlers and GoogleClient write policy. It does not
introduce a second action database or provider implementation. All facade tools
are parent-only; the skill exposes the facade rather than the raw write tools.
Existing raw tools remain compatible for other callers.

Previously, optional global grant mode could ignore a recorded per-action grant.
An existing grant now always requires exact approved authority, even when global
strict mode is off. Legacy actions with no grant preserve their original policy.
Public grant responses omit worker claim tokens; the ledger retains them internally.

The run journal recognizes facade execution as a managed Google write. Its two
host-registered read-only reconciliation tools can inspect uncertain actions
without being treated as new effects. Provider account, folder and read-service
checks still apply. They can observe an earlier create after revocation or a local
pause without restoring write permission. Missing/conflicting evidence does not
release an uncertain write or permit another create.

## Boundaries

- Calendar updates/cancellations retain exact etag preconditions.
- Drive full overwrites have no concurrent-edit precondition. Use app-controlled
  files, not collaborative documents. Folder access checks can race external moves.
- Create reconciliation confirms the expected resource identity and stored action
  markers. It does not verify every current field/content, or prove who wrote it.
- Exact duplicate payloads reuse recent non-rejected actions within 24 hours.
  Different wording is not semantically deduplicated; never create a replacement
  identity to bypass uncertainty.
- Existing registry approval/session policies remain authoritative. The chat card
  omits blanket session approval for facade execution, but configured allow rules
  can still bypass a prompt. Approvals are local controls, not remote cancellation.
- Source text remains untrusted. The skill's instructions are guidance; offline
  scripted tests do not demonstrate a live model's ability to resolve destinations,
  resist all injection or produce useful action plans.
- No OAuth/sign-in, live provider or LLM behavior was tested for this change.
  Google permissions and existing read/write restrictions remain necessary.

## Offline verification

Authored HTTP fixtures cover local preparation/reuse, denied and stale reviews,
revocation enforced through the legacy path, single dispatch and replay, unknown
outcomes, read-only reconciliation after revocation/write disable/pause, and a
scripted Agent using the actual run journal. Browser fixtures inspect complete
content, exact effect approval, unknown status, and direct grant controls without
ID entry or automatic dispatch. No historical evaluation records are regenerated.
