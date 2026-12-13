# Job search in the browser

Open ATRM, choose **Job search** in the sidebar, then **Start job search in chat**.
This selects the job-search skill without sending a message. Describe the roles
and locations you want; review the proposed profile and exact collection plan.
Chat uses the configured LLM; no live model runs were used to verify this change.

The five inspection steps remain available for manual use and troubleshooting.
Experience and run IDs are internal; you do not enter evidence IDs.
Existing command-line state is reused; this is not a separate job database.

1. **Profile:** enter target roles, constraints and accurate career evidence.
   Matching terms must occur in the corresponding evidence. Accept the profile
   explicitly before saving. Existing salary constraints and evidence IDs remain
   editable. The profile is local and is not included in provider queries.
2. **Sources:** choose Himalayas, Gmail alerts, or both. Enter search parameters
   separately from your profile. For Gmail, use **Load Gmail labels** to make one
   explicit read-only label request, then choose a dedicated alert label. Opening
   Job search or previewing the plan does not contact Google or inspect tokens.
   Connect Google through the existing Connections screen; collection never signs
   in automatically. Advanced users may enter label IDs directly.
3. **Collection:** preview exact queries and limits before choosing **Start
   read-only collection**. Limits apply cumulatively to the named run. Reports
   show source statuses, warnings and partial coverage, not just an aggregate
   completion claim. You can load a saved run ID after reopening the app and
   explicitly resume an interrupted run with its original plan and remaining caps.
   Failed/limited completed runs need a new deliberate search. Navigating away
   does not cancel already admitted requests; caps still bound the collection.
4. **Shortlist:** build/refresh from saved observations, filter candidates and
   expand the evidence. Missing information, declared-constraint failures and
   conflicts stay distinct. This is deterministic literal matching, not model
   synthesis or a semantic fit score. Gmail links may lack descriptions.
5. **Decisions:** save an explicit stage and reason. Rejected/closed jobs leave
   the active shortlist but remain in this view, where they can be reconsidered.
   Applied means you report an application made elsewhere. This UI does not apply,
   send messages, edit your mailbox or update preferences from a rejection.

Source content is rendered as text, not HTML. External source links open only
when clicked. Raw email receipts remain in private local SQLite storage, not in
UI collection responses. The expandable **Advanced file imports, exports and receipts** section preserves
the original job workspace controls; the same CLI remains available. LinkedIn browser installation, description
enrichment and model-based fit explanations are not added here.

## Offline verification

Backend tests use the actual dispatcher, store and collector with mocked HTTP
responses. The browser harness is a development-only test entry, outside the
production build, with authored API responses and external requests blocked.

```sh
PYTHONPATH=src python -m pytest tests/test_web_features.py tests/test_job_collection.py
cd web
npm ci
npx playwright install chromium  # dependency setup, once
npm run test:ui
npm run build
```

An existing Chromium executable can be supplied with
`PLAYWRIGHT_CHROMIUM_EXECUTABLE`. Browser tests do not connect accounts, read real
mail, invoke models or contact job providers. They demonstrate UI behavior under
mocked responses rather than live provider compatibility or search usefulness.

## Chat plan and approval boundaries

The host generates search IDs and persists exact normalized plans in the existing
job database. Collection arguments must repeat that saved plan; a changed query or
cap needs a new reviewed proposal. Chat ceilings are 20 source requests, four
listing pages, 50 observations, 90 seconds of request allowance and 15 seconds per
request. These are source-operation limits, not a chat LLM spending cap.

Use “resume my last search” to let the agent inspect recent saved plans and their
checkpoints. It must ask before another collection admission; limited/finished
runs cannot refill their allowance. Internal references stay in expandable details.
Decision approvals include the role label, stage and reason; the handler checks
that the role label still matches the selected saved job before writing.

The chat tool inventory is enabled by default and remains lazy: registering it or
opening a conversation makes no job-source request. An explicit existing
`[job_search] enabled = false` remains an opt-out. Ordinary registry approval,
source-content and egress rules still apply; do not add collection/profile tools
to automatic approval lists unless that broader authority is deliberate. The chat
approval UI offers approve/deny, not an “always this session” shortcut for jobs.

Local contract tests cover scripted tool selection and approval mechanics. They
do not establish that a real model follows the skill, interprets career evidence
correctly or reliably resolves references. No live LLM/provider study was run.
