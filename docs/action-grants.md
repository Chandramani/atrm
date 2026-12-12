# Exact action approval

Set `require_action_grants = true` inside `[google]` to require a versioned grant before
admitting a new Calendar or Drive action. This is opt-in; existing interactive approvals
and configured tool policies continue to apply. A tool-name allowlist does not bypass an exact
grant when this setting is enabled. Gmail sending is not implemented.

1. Ask the agent to call `google_action_prepare` with the operation, stable action ID and its
   exact arguments. Preparation performs no Google write and grants no authority.
2. Inspect locally: `atrm grants show ACTION_ID`. Check the operation, account fingerprint,
   payload, current scope match and version.
3. Approve that version: `atrm grants approve ACTION_ID --version 1`.
4. The original write tool can now execute the identical action. Changed arguments, account,
   workspace or revision precondition need a new authorization. IDs cannot be rebound.
5. Revoke using the current version: `atrm grants revoke ACTION_ID --version 2`.

Approval decisions and admissions are retained with their exact bindings and versions in the
existing private action database. The version is rechecked in the same transaction that admits
the action. Revocation prevents later admission; it does not cancel an effect already admitted
or in flight. A succeeded effect is not permission for another effect.

Use `google_action_status` for local state and `google_action_reconcile` for read-only evidence
about an uncertain create, including after revocation. Reconciliation keeps existing resource
IDs and the stable pre-rename provider markers. An expired claim is uncertain, not evidence of
worker death. Updates/deletes without sufficient evidence require manual provider inspection;
unknown outcomes never authorize a new write or automatic retry. No exactly-once delivery or
remote rollback guarantee is made. Current provider scope and account still constrain reads.

The action payload retains existing preconditions: Calendar edits bind the exact ETag and
notification choice. Drive's existing unconditional update behavior is unchanged; a grant does
not invent missing provider revision protection. These contracts are tested with fake transports,
not real accounts or delivery.
