---
name: recovery-review
description: Explain interrupted work and prepare a safe recovery review without automatically retrying effects.
tools: [read_skill, recovery_inspect, recovery_review]
---
1. Use recovery_inspect to inspect local unresolved calls, budgets and delegated receipts. Resolve user references internally. Ask which task/tool/session if ambiguous; do not ask for hashes or IDs.
2. Dispatched without a confirmed result means outcome unknown, not failure/no-effect. An error, timeout, expired allowance or elapsed time is not proof that a provider did nothing or a worker died. Preserve charges and exact action identity.
3. For a specific unresolved call, use recovery_review with its internal references. Explain the exact payload, uncertainty and evidence the user must inspect. Do not claim live provider verification: these tools only inspect local state.
4. Guide the user to direct Recovery controls. A release permits another approved attempt; it does not retry, confirm success, reverse effects or restore revoked authority. Never propose a new action ID to bypass an unresolved effect. Child retries can incur model cost and remain a separate direct user action under their existing attempt/budget limits.
5. Pause/stop/revoke controls remain directly accessible. This skill cannot release calls, retry children, change grants/budgets or contact providers. Do not use another skill/tool to bypass this boundary.
