# Job-source collection

The collection layer connects the existing local job pipeline to **Himalayas' public
JSON search API** and **scoped Gmail alert reads**. Both adapters and the coordinator
are implemented and tested with mocks. Neither has been validated with a live source
or real account in this change. There is no LinkedIn installation, browser connection,
interactive sign-in or model invocation here.

The first Himalayas transport is the documented JSON API, not the hosted MCP server.
This avoids assuming that the MCP service returns the same envelope as its API.
The hosted MCP integration and authenticated LinkedIn discovery remain separate work.

## Review a plan without contacting sources

Create `job-sources.json` inside your ATRM workspace:

```json
{
  "version": 1,
  "sources": [
    {
      "id": "himalayas-python",
      "adapter": "himalayas",
      "query": {"keyword": "Python", "country": "India", "sort": "recent"}
    },
    {
      "id": "linkedin-alerts",
      "adapter": "gmail",
      "query": {"label_ids": ["YOUR_DEDICATED_GMAIL_LABEL_ID"]}
    }
  ],
  "limits": {
    "requests": 20,
    "pages": 4,
    "records": 50,
    "wait_seconds": 120,
    "request_timeout": 15
  }
}
```

Use a real Gmail label ID when eventually authorizing account access, not a guessed
display name. Pick a dedicated job-alert label. No label is looked up automatically.
Plans permit only keyword/country/seniority/employment-type/company/sort parameters
for Himalayas, and label IDs for Gmail. They cannot set endpoints, credentials,
provider tools or arbitrary follow-up URLs. Queries come from this operator-supplied
plan; the collector does not read a career profile or send resume contents.

```sh
atrm jobs collect --plan job-sources.json --run search-001
```

Without `--live`, this returns a normalized plan only. It does not construct HTTP
or Google clients, inspect sign-in storage, create the job database or call a model.
It does not test source availability. A model key is unnecessary.

## Later activation: not run for this change

Only after separately authorizing source access, the same command with `--live`
permits source reads. That flag is the activation boundary; there is no automatic
collection on startup, while listing a shortlist, or through the job-search skill.

```sh
# This is a LIVE source command; it was not executed against real services.
atrm jobs collect --plan job-sources.json --run search-001 --live
```

Gmail reuses an existing configured Google connection with Gmail read permission.
It never invokes login. Missing configuration, missing permission, expired access,
throttling and errors become source observations. Existing token refresh can occur
through GoogleClient when source access is explicitly activated; this is different
from an interactive sign-in.

Each Gmail list request includes the selected label IDs, `includeSpamTrash=false`
and the existing `[google].gmail_query` when set. A plan cannot add query fragments
that broaden that configured scope. Only message IDs returned by those list requests
are opened, and each returned message's ID and selected labels are checked again.
This is not an atomic guarantee that label/query membership cannot change between
listing and reading. There are no thread, attachment or write calls.

Text/plain and text/html MIME parts are decoded for the existing LinkedIn-link
parser; attachment bodies are neither fetched nor parsed. The parser retains mail
message IDs but does not infer titles, employers or descriptions from alert wording.
It does not authenticate the sender, expand redirects or support every alert format.

Himalayas requests go to the fixed HTTPS search endpoint with redirects disabled.
The adapter preserves original application links unchanged and includes Himalayas
attribution in source references. Opaque provider IDs remain separate identities,
so a generic application URL does not collapse unrelated vacancies. It does not
invent a job-page URL for an opaque ID. Known expired Himalayas records are excluded
from active shortlists while private historical observations remain available.
Jobs can close before their advertised expiry; current employer verification is
still absent.

Country, timezone, salary and seniority data are treated conservatively. A non-empty
timezone restriction is not converted into a country-eligibility claim. Multiple
seniority values are not collapsed into one. Missing values remain unknown; HTML
is converted to visible text while the bounded original response remains in the
private receipt. No application links are followed.

## Limits and continuation

Limits are cumulative for one named run, including resumes:

- `requests`: admitted source data operations, including Gmail list and individual
  message reads, failed requests and interrupted attempts. This does not count DNS,
  TLS, OAuth token refresh or other transport setup as separate operations.
- `pages`: listing/search operations across all sources. Individual Gmail message
  reads use requests but not pages. Pagination is interleaved across sources.
- `records`: normalized vacancy observations, including duplicates across sources;
  this is not a count of unique jobs. A response beyond the remaining cap is retained
  privately, but only the admitted subset enters the pipeline and the source stays partial.
- `wait_seconds`: source-request allowance. Each request reserves up to
  `request_timeout` before dispatch. Finished requests settle to elapsed time capped
  by their reservation; an interrupted attempt keeps its full reservation. This is
  not a hard CPU/process wall-clock limit or an LLM dollar budget.

At most 200 requests, 20 listing pages and 500 observations may be configured per
run; each request timeout is at most 60 seconds. Limits cannot be increased under
an existing run ID. A new run is a new explicit operation, not an account-wide quota.
Bounded responses up to 5 MB are retained; the Himalayas transport also bounds its
streamed body. Gmail uses the existing client's JSON buffering before the collector
applies its retention limit.

Search follows Himalayas pages until an empty page, not a short page or estimated
total count. Repeated pages/tokens stop with warnings. Gmail listing cursors and
pending message IDs persist separately, so resuming can finish a listed batch
without listing it again. Deleted messages are reported while other listed messages
can continue. Authentication failures and throttling stop that source without
automatic retries or waiting; other sources may still complete.

Inspect and explicitly resume:

```sh
atrm jobs collection-status --run search-001
# LIVE source command; only after authorization:
atrm jobs collect --plan job-sources.json --run search-001 --resume --live
```

An OS lock prevents two local processes from running the same collection ID at
once. Process death releases the lock; no timeout is treated as evidence that an
old worker died. These are local-process controls, not distributed coordination.
The lock branches are implemented for POSIX and Windows; verification here is on
macOS, not Windows runtime certification.

Before each read, the request admission and allowance reservation commit. A completed
step atomically commits the source snapshot, normalized observations, bounded raw
response/digest, receipt and updated cursor/counters. A crash before that commit
leaves an unknown, charged attempt. A crash afterward resumes from the committed
cursor, even if the process had not updated its in-memory state yet. Resuming is
explicit and cannot change queries, limits, adapter/source-file fingerprints, Gmail scope or account
binding. The binding stores a digest of Google session identity, not its token. Source-file
fingerprints are not a full dependency or environment attestation.

Finished and limited runs never issue more requests when invoked again. Use a new
run ID for a separately authorized new attempt. `finished` means the coordinator
finished processing, not that every source succeeded; inspect per-source statuses.
A failure must not be interpreted as a successful empty job search.

## Evidence, privacy and remaining work

Admissions, run state and receipts live in the existing private `jobs.sqlite` file.
Raw receipts can contain complete Gmail text/HTML, message metadata and job HTML.
They are not printed by the collector, sent to an LLM or exported to the workspace.
The shared snapshot pipeline keeps digest references to them. Career profiles and
pipeline decisions are not modified by collection. Existing source-content defenses
continue to apply when imported data is later read by the agent or exported.

The store is private local storage, not encryption, automatic retention/deletion,
semantic integrity against manual database edits, or a promise of source authenticity.
Do not publish real receipts or emails. Exceptions shown as source statuses are
sanitized; authentication headers, refresh tokens and arbitrary exception text
are not added to collection reports.

Offline tests use authored responses, mock HTTP/Google clients and process/commit
fault seams. They establish local contracts, not live API compatibility, Gmail
query quality, source coverage, ranking usefulness or model behavior. The next
step is a separately approved, small read-only source pilot. LinkedIn browser/MCP
installation, sign-in, additional providers, model calls and applications remain
outside this change. Historical evaluation records remain unchanged.

Reference contracts inspected on 7 December 2026:

- [Official Himalayas API documentation](https://himalayas.app/api).
- [Official API OpenAPI specification at 89ccfd8](https://github.com/Himalayas-App/remote-jobs-api/blob/89ccfd8513ef0dc4074d72616fbb6ba1ea4effd5/openapi.json).
- ATRM's existing GoogleClient and Gmail MIME helpers. Documentation reads and
  GitHub source inspection did not request job or mailbox data.
