# Request budgets and durable sub-agent jobs

## Request budget (opt-in)

With `[budget] enabled = true` in `atrm.toml`, every model request of one task draws on one
budget: the agent's own turns, history summaries (before and during the task), the quarantine
reader, `ask_reader`, each web research turn and every sub-agent request. Each newly accepted task
gets a new budget id. Without a `[budget]` block nothing changes: no budget rows are written and
the client keeps its usual retries.

This is a **local conservative spending guard, not a provider-enforced billing limit**.

- Before a request is sent, a charge is written to the session's run journal reserving one request,
  the model's configured `reserve_input_tokens`, the request's `max_tokens`, its bounded web-search
  count and, with `max_spend`, the most that could cost at your configured rates.
- After the reply, the charge is settled from the usage the provider reported (input, cache read,
  cache write, output, searches).
- When usage is missing or malformed, or a request raises or is cancelled after it may have been sent,
  the full reservation stays charged (`uncertain` or `failed`). If the policy has token or spend caps,
  the budget stops. Unknown usage is never counted as zero. A request that allowed web search
  settles only from a search count the provider adapter reports; a missing count is unknown, and
  searches are never inferred from the reply's content. The OpenAI Responses and Gemini adapters
  only derive a count from the reply's search items or queries (kept for the unbudgeted usage
  display), so with a budget a search-enabled request through them keeps its reservation and stops.
- If a reply reports more than its reservation, that is recorded as an overrun and the budget stops.
- Requests are refused before they are sent in these cases: a cap would be exceeded, the deadline has
  passed, the model has no `[budget.models."<id>"]` entry, or the request needs a rate you have not set
  (cache writes, web search). Prices and model names are never assumed, and `[pricing]` is not used.
- Provider SDK retries are turned off (`max_retries = 0`) while a budget is enabled. A client that
  still retries on its own is refused.
- Reopening a budget (after a restart, or to retry a sub-agent job) reads its stored policy and
  charges. Raising a cap in `atrm.toml` later does not refill it, and nothing the model sends can
  change a cap. A budget is reopened and charged only by the session that owns it; another
  session's budget id is refused. Read-only inspection (`atrm recovery --budgets`) lists every session.

Job collection keeps its own network quotas. They are not part of this budget.

## Durable read-only sub-agent jobs

Each `delegate` call writes a job record before its sub-agent sends any request. The record holds the
brief, the model, the read-only tool set, the skill scope, the parent session, run and call, the
budget id and the attempt bound (`subagent_max_attempts`). Each attempt holds a claim token. A result
is stored only while that attempt still holds the claim, so a second claimant or a late result from
an older attempt is rejected. A job is marked interrupted only by the holder of the session's lock.
A timeout is not taken to mean that a worker has stopped.

When an interrupted run is recovered, a delegate call with a completed receipt is answered from that
receipt without any new model or tool request. Before that happens, all of these are rechecked:

- the skill scope and the read-only tool grant;
- every source the sub-agent read, against its byte revision in the workspace.

If anything changed, was deleted or was revoked, the receipt is not reused. The same applies when the
sub-agent read remote content, or used a tool that gives no revision evidence. In those cases the call
stays "outcome unknown" and the receipt is kept as history. A reused receipt that read outside content
re-taints the session.

Retrying is never automatic:

    atrm recovery --budgets --children [--session S]
    atrm recovery retry-child --session S --job JOB_ID

A retry runs the same brief against the same budget, and is refused once the job has used all its
attempts or its budget has stopped.
