# Job search: saved evidence and bounded collection

ATRM can now take an explicitly saved career profile and source snapshots through
imports, deduplication, evidence matching, a shortlist and local pipeline decisions.
The core commands are an implemented **offline workflow**. The additional
[collection layer](job-collection.md) has tested Himalayas JSON API and scoped Gmail
adapters behind explicit activation. Separate bounded pilots have exercised a
first Himalayas page and five Gmail alert reads; those runs do not establish
pagination, recovery, relevance or end-to-end search quality. LinkedIn browser installation/sign-in and hosted MCP
integration remain separate work.

## Browser workflow

Choose **Job search** in the sidebar for profile editing, source selection, an
explicit collection preview, evidence-backed shortlists and saved decisions.
See [the browser walkthrough](job-search-ui.md). Opening the screen is local;
provider reads require explicit approval. Manual inspection controls make no model
calls; **Start job search in chat** selects the agent-led route and uses your
configured model. Evidence and run IDs are handled internally.

## Run without a model key

From an installed ATRM checkout:

```sh
atrm jobs demo --directory /tmp/atrm-job-demo
cd /tmp/atrm-job-demo
atrm jobs shortlist
atrm jobs pipeline
```

Choose a new or empty directory. The demo refuses to overwrite an existing project.
It writes an offline-only `atrm.toml`, authored inputs in `workspace/`, a private
`.atrm/jobs.sqlite` store and `workspace/shortlist.json`. It does not load API keys,
open a browser, contact a source, call a model, submit an application or send a message.
The demo settings intentionally do not configure a model for agent use.

The bundled [authored fixture](../src/atrm/jobs/fixtures/demo.json) has five source
snapshots: browser discovery, alert emails, public-provider discovery, Himalayas,
and an expired provider. These are fictional inputs in our import format, not
captures of those services. The initial result has seven unique vacancies: two
`consider`, three `needs_review` and two `mismatch`. Discovery remains `incomplete`
because a source is partial and another expired. These are deterministic fixture
observations, not a search-quality or live-model evaluation.

Copy a job ID from the report to record your decision:

```sh
atrm jobs mark JOB_ID interested --reason "Relevant search experience"
atrm jobs mark JOB_ID rejected --reason "Wrong balance of technical ownership"
atrm jobs shortlist --output shortlists/current.json
```

Stages are `new`, `interested`, `rejected`, `applied`, `interview` and `closed`.
`applied` records your report of an application made elsewhere; it does not submit
one or prove an external effect. Decisions have a separate append-only local
history. Rejected and closed records leave the active shortlist but remain in the
pipeline and source history. New imports and replay cannot reset your decision.

## Bound the shortlist for review

By default `atrm jobs shortlist` shows every active job. To review only the top of
the existing ranking, pass a strictly positive integer:

```sh
atrm jobs shortlist --limit 3
atrm jobs shortlist --limit 3 --output shortlists/top3.json
```

`--limit N` returns the first N active entries in their existing deterministic
order, each with its full evidence, constraints and source references. If fewer
than N are active, all are returned. A limited report adds a `selection` object:

```json
{
  "selection": {
    "limit": 3,
    "total_jobs": 7,
    "returned_jobs": 3,
    "truncated": true
  }
}
```

- `limit`: the N you asked for.
- `total_jobs`: the complete active shortlist count before slicing. Archived
  (rejected/closed) and expired jobs are not in it; they stay in `archived_jobs`
  and `expired_jobs`.
- `returned_jobs`: how many entries this report contains.
- `truncated`: `true` when active jobs were left out of this view.

`discovery_status`, `incomplete_sources`, `sources`, `archived_jobs` and
`expired_jobs` always describe the complete inventory, not the limited view.
Without `--limit` the report is unchanged and has no `selection` key. With
`--output`, the saved file has the same limited jobs and `selection` as the
printed report (the printed report additionally carries the `export` receipt,
whose `jobs` is the number saved). Export paths stay inside the workspace, files
are private, and provenance is recorded exactly as for an unlimited export.

Zero, negative and non-integer values such as `0`, `-1`, `1.5` or `abc` are
rejected when the command line is parsed, before any database or file is created.
There is no upper bound; a large N simply returns everything. The `jobs_shortlist`
agent tool takes no limit and still returns the full shortlist.

**This is a presentation limit, not a collection limit.** `--limit` only bounds
how many already imported opportunities are displayed or exported. It does not
fetch, rerank, archive, delete or change jobs, the profile, pipeline decisions,
decision history or source snapshots; jobs outside the view are still stored and
reappear when you omit or raise the limit. The `limits` in a
[collection plan](job-collection.md) (requests, pages, records and wait time) are
different: they bound what a source run may request and retain. Neither setting
affects the other.

## Your career profile

Put `career.json` in your configured workspace, then explicitly accept it:

```sh
atrm jobs profile --file career.json
atrm jobs profile
```

A profile has this shape:

```json
{
  "target_titles": ["AI Engineer"],
  "required": {
    "countries": ["India"],
    "work_arrangements": ["remote"],
    "seniority": ["senior"]
  },
  "evidence": [
    {
      "id": "career-search",
      "text": "Built search systems and Python tooling.",
      "terms": ["search", "Python"]
    }
  ]
}
```

Use your own accurate evidence. Terms must occur in their associated evidence
text; that check does not verify the career claim or interpret negation. Profile
revisions are content-addressed and retained separately. Importing a job or
recording a rejection never updates the active profile. The agent has no profile
write tool. It can suggest edits; you apply them explicitly through the CLI.

Optional `required.salary_min` is an annual amount and needs `required.currency`.
The matcher checks whether a declared annual salary range can reach that amount.
It does not convert currencies, infer missing compensation or guarantee an offer.
Unknown periods and different currencies remain unknown.

## Source snapshots

Save a JSON file inside the workspace and import it:

```sh
atrm jobs import source-1.json
```

The common contract for saved browser/API/career-site observations is:

```json
{
  "version": 1,
  "source": "example-company-watchlist",
  "kind": "company_careers",
  "status": "ok",
  "retrieved_at": "2026-12-06T10:00:00Z",
  "evidence_type": "authored_fixture",
  "jobs": [
    {
      "url": "https://careers.example/jobs/one",
      "title": "Senior AI Engineer",
      "company": "Example Company",
      "description": "Build search systems and Python tooling.",
      "countries": ["India"],
      "work_arrangement": "remote",
      "seniority": "senior",
      "closed": false
    }
  ]
}
```

Supported kinds are `linkedin_browser`, `public_jobs`, `linkedin_alerts`,
`himalayas` and `company_careers`. Use `imported_snapshot` for observations you
actually imported; use `authored_fixture` for made-up inputs. These labels are
operator declarations, not source authentication or proof that a provider ran.

Statuses are `ok`, `partial`, `failed`, `expired`, `throttled` and `unavailable`.
A failed source cannot also claim successful job records; use `partial` if some
observations were retained. Optional `warnings`, `filters_dropped`, `pagination`
and `provider_meta` preserve incomplete-result and recovery information. These
fields do not trigger retries, login or any instruction from the provider.
An `ok` snapshot means the import declared success, not that discovery is exhaustive.

For `linkedin_alerts`, supply `messages` instead of `jobs`:

```json
{
  "version": 1,
  "source": "saved-linkedin-alerts",
  "kind": "linkedin_alerts",
  "status": "ok",
  "retrieved_at": "2026-12-06T10:00:00Z",
  "evidence_type": "authored_fixture",
  "messages": [
    {
      "id": "authored-mail-1",
      "text": "https://www.linkedin.com/jobs/view/101/",
      "html": "<a href='https://www.linkedin.com/jobs/view/101/'>View role</a>"
    }
  ]
}
```

The parser extracts numeric LinkedIn vacancy links from text and HTML, keeps
message IDs, and deduplicates repeated links. It does not infer employer, role
or description from email wording. Unrecognized non-empty alert inputs produce
a partial-source warning. This is a saved-message parser, not a Gmail reader or
a parser for every LinkedIn email/redirect format.

## Identity, evidence and uncertainty

The store retains original snapshot content with a canonical-JSON SHA-256 digest,
normalized observations and all source references. It links vacancies by LinkedIn
job ID and exact canonical posting/employer URLs. `employer_url` must identify
a particular vacancy, not a company homepage or generic careers landing page. It does not merge on title and
company alone. Tracking queries on non-LinkedIn URLs are retained because they
may identify different jobs. If a new observation bridges two existing records,
import rolls back and asks for manual reconciliation rather than lose decisions.

Assessment checks declared constraints and literal term overlap between your
career evidence and job descriptions. Reports include career evidence IDs, exact
job excerpts, source links, snapshot digests, missing fields and conflicting fields.
Matching terms are not proof of suitability, semantic understanding or a confidence
percentage. Title overlap and distinct evidence terms only order the shortlist.

Missing evidence remains unknown. Remote does not imply worldwide eligibility.
Conflicting observations remain visible rather than silently choosing a winner;
even changed wording can require review. Reports show the latest reported status
per source and keep full source history. An older successful observation can remain
in the inventory after a later failure; it is never marked as newly retrieved.
There is no automatic expiry policy or live employer verification yet. Check source
dates and verify vacancies before acting.

## Use through the agent, when separately authorized

Choose **Job search → Start job search in chat**, or select the `job-search`
skill in a conversation. Ask for roles and locations in plain language. The host
saves a proposed plan locally; collection needs a separate approval showing exact
sources, queries and caps. Tools are available by default; `[job_search] enabled =
false` explicitly disables them. Existing explicit opt-outs remain respected.

The agent reads saved preferences, asks for missing experience, and proposes
`jobs_save_profile` for approval. Evidence IDs are generated internally. It uses
`jobs_prepare_search`, then `jobs_collect` with the exact saved plan. The host
creates the run ID; users never need to enter it. `jobs_gmail_labels` resolves a
selected label through an approved read-only lookup. `jobs_collection_status`
inspects checkpoints without network access. Existing shortlist, pipeline, import
and decision tools reuse the same database. Profiles and decisions require approval;
collection never signs in, follows application URLs, applies or sends messages.

Chat itself uses the configured LLM. Collection has no internal model calls, and
all implementation tests use scripted responses/mock HTTP only. This change does
not establish live model planning quality, accurate interpretation of references,
or real provider compatibility. The skill excludes generic sending, filesystem,
browser and memory tools; it is an application scope, not an OS sandbox. Model
interpretation is not proof of eligibility or current job validity.

Input and export paths stay inside the visible workspace. Imported snapshots and
exported shortlist files retain outside provenance and quarantine eligibility in
the shared taint record, including when read in a later session. This is local
provenance bookkeeping, not protection against arbitrary manual file/state edits
or concurrent independent processes rewriting that record. The SQLite file and demo
profile/snapshot files are private local files. The database retains raw alert
content, career evidence and historical profile revisions; it is not encrypted
storage or a deletion service. Exported shortlists can also contain private career
excerpts. Do not commit them. The ordinary workspace and state paths are ignored
by Git.

## Collection and remaining integration work

The [collection guide](job-collection.md) describes the implemented Himalayas JSON
API and Gmail adapters, plan-only defaults, explicit live activation, immutable
limits, source receipts and interruption recovery. Their tests use mocks; no live
source pilot or model evaluation has been run. They produce the shared snapshot
contract above and preserve local pipeline decisions.

Still proposed: a separately approved read-only source pilot; a reviewed and pinned
LinkedIn browser connector with discovery-only permissions and explicit session
controls; hosted MCP/public-provider adapters; and semantic matching evaluation.
No installation, sign-in, source request, model evaluation, outreach or application
is authorized merely by this roadmap. Historical meeting-review and injection
evidence remains unchanged and does not measure this new workflow.

Explicit export completion verification is available offline:

```sh
atrm jobs shortlist --limit 3 --output shortlists/top3.json --verify
atrm jobs verification RECEIPT_ID
```

`--verify` requires `--output`. It computes the report once from a consistent logical
input snapshot and one as-of time, writes the private export, and checks its exact
UTF-8 bytes at the requested workspace path. `completion` contains the receipt ID,
original contract (including an absent limit), report, logical inputs, SHA-256 digest,
as-of and observation times, and typed acceptance evidence. Receipts are private,
append-only records in the existing job store. They do not attest current posting
validity or semantic job suitability.

`verification` returns immutable `historical` proof alongside a new `current` check.
Altered bytes fail; missing evidence is unknown; changed logical inputs make current
acceptance unknown even when the old bytes remain intact. It never regenerates the
report against later inputs or time. Both explicit operations exit nonzero when
current acceptance is failed or unknown. Without `--verify`, output is unchanged.

Application code can bind a `CompletionCheck` with an original JSON contract and a
host checker, then pass it as `completion=` to `Agent.run` or `Live.ask`. A run's
`status` describes model termination; its separate `verification` is
`not_requested`, `verified`, `failed`, or `unknown`, with a reason and evidence.
Checkers observe host evidence and run once. Model text cannot select the checker,
approve its own work, or alter the contract. Ordinary chat has no acceptance
contract. No automatic repair, additional model call, write permission or recovery
replay is introduced by verification.
