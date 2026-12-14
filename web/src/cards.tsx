import { RuntimeReview } from "./runtime-review";
// The cards ATRM's tool calls are drawn as. Each takes the tool's arguments and its
// result and shows them as the thing they are: a file, a search, an inbox, a day's agenda.

import React, { useState } from "react";
import { GoogleActionReview } from "./action-review";

import { firstLines, parseResult, type Parsed, shorten } from "./parse";

type Status = "inProgress" | "executing" | "complete";
export type ToolProps = { name: string; parameters: any; status: Status; result: string | undefined; toolCallId?: string };

// What the server says about each tool call, by id: whether a sub-agent made it, and so on.
export type Progress = { number: number; steps: number; tool: string; target: string };
export const ToolNotes = React.createContext<Record<string, { subagent?: number | null; note?: string; progress?: Progress }>>({});

// What a drawn interface needs from the page: whether the session has read outside content, and
// how to send a follow-up question on the user's behalf.
export const Session = React.createContext<{ outside: string | null; ask: (text: string) => void; openControls?: (area: "memory" | "recovery" | "skills" | "connections" | "grants" | "operations") => void }>({
  outside: null,
  ask: () => {},
});

const LABELS: Record<string, string> = {
  list_files: "Listed files",
  read_file: "Read a file",
  search_files: "Searched your files",
  write_file: "Wrote a file",
  append_file: "Added to a file",
  edit_file: "Edited a file",
  read_skill: "Read a skill",
  remember: "Saved to memory",
  recall: "Searched memory",
  read_scratch: "Read from the scratchpad",
  save_note: "Saved a working note",
  delegate: "Sub-agent",
  ask_reader: "Asked the reader",
  web_research: "Researched on the web",
  present: "Drew a view",
  drawing_guide: "Read the drawing language",
  gmail_search: "Searched Gmail",
  gmail_read: "Read an email",
  gmail_thread: "Read a conversation",
  calendar_events: "Checked the calendar",
  calendar_list: "Listed calendars",
  drive_search: "Searched Drive",
  drive_read: "Read a Drive file",
};

function Badge({ tone, children }: { tone: "warn" | "info" | "bad" | "ok"; children: React.ReactNode }) {
  return <span className={`atrm-badge atrm-${tone}`}>{children}</span>;
}

function Shell({
  name, status, parsed, summary, children, open = false,
}: {
  name: string; status: Status; parsed: Parsed; summary?: React.ReactNode; children?: React.ReactNode; open?: boolean;
}) {
  const [expanded, setExpanded] = useState(open);
  const working = status !== "complete";
  return (
    <div className={`atrm-card ${parsed.failed ? "atrm-card-bad" : ""}`}>
      <button className="atrm-card-head" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
        <span className={`atrm-dot ${working ? "atrm-dot-live" : parsed.failed ? "atrm-dot-bad" : "atrm-dot-done"}`} />
        <span className="atrm-card-title">{LABELS[name] ?? name.replace(/__/g, " · ")}</span>
        {summary ? <span className="atrm-card-summary">{summary}</span> : null}
        <span className="atrm-card-badges">
          {parsed.outside ? <Badge tone="warn">outside content</Badge> : null}
          {parsed.quarantined ? <Badge tone="info">read in quarantine</Badge> : null}
          {parsed.offloaded ? <Badge tone="info">saved to scratchpad</Badge> : null}
          {parsed.failed ? <Badge tone="bad">not run</Badge> : null}
        </span>
        {children ? <span className="atrm-chevron">{expanded ? "▾" : "▸"}</span> : null}
      </button>
      {parsed.failed ? <div className="atrm-error">{parsed.error}</div> : null}
      {expanded && children ? <div className="atrm-card-body">{children}</div> : null}
    </div>
  );
}

function Pre({ text, lines = 14 }: { text: string; lines?: number }) {
  const { shown, more } = firstLines(text, lines);
  return (
    <>
      <pre className="atrm-pre">{shown}</pre>
      {more ? <div className="atrm-muted">{more} more lines</div> : null}
    </>
  );
}

function Quarantined({ data }: { data: any }) {
  return (
    <div className="atrm-quarantine">
      <p>{data.summary}</p>
      {data.facts?.length ? (
        <ul>{data.facts.map((fact: string, i: number) => <li key={i}>{fact}</li>)}</ul>
      ) : null}
      {data.asks_the_reader_to?.length ? (
        <div className="atrm-alert">
          <strong>This content tried to give instructions:</strong>
          <ul>{data.asks_the_reader_to.map((ask: string, i: number) => <li key={i}>{ask}</li>)}</ul>
          <span>They were not followed.</span>
        </div>
      ) : null}
    </div>
  );
}

function FileChange({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const body = name === "edit_file" ? null : parameters?.content ?? "";
  return (
    <Shell name={name} status={status} parsed={parsed} summary={<code>{parameters?.path}</code>} open={status !== "complete"}>
      {name === "edit_file" ? (
        <div className="atrm-diff">
          <pre className="atrm-pre atrm-removed">{parameters?.old_text}</pre>
          <pre className="atrm-pre atrm-added">{parameters?.new_text}</pre>
        </div>
      ) : (
        <Pre text={body} />
      )}
    </Shell>
  );
}

function FileRead({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const data = parsed.data;
  return (
    <Shell name={name} status={status} parsed={parsed}
           summary={<><code>{parameters?.path ?? parameters?.name ?? data?.name}</code>{data?.lines ? <span className="atrm-muted"> lines {data.lines}</span> : null}</>}>
      {parsed.quarantined ? <Quarantined data={data} /> : data?.text ? <Pre text={data.text} /> : parsed.text ? <Pre text={parsed.text} /> : null}
    </Shell>
  );
}

function Search({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const matches: string[] = parsed.data?.matches ?? [];
  const groups = new Map<string, string[]>();
  for (const match of matches) {
    const [file, ...rest] = match.split(": ");
    const path = file.replace(/:\d+$/, "");
    groups.set(path, [...(groups.get(path) ?? []), rest.join(": ") || "(file name)"]);
  }
  return (
    <Shell name={name} status={status} parsed={parsed}
           summary={<>“{shorten(parameters?.query, 40)}” <span className="atrm-muted">{status === "complete" ? `${matches.length} matches in ${groups.size} files` : ""}</span></>}>
      {[...groups.entries()].slice(0, 12).map(([path, lines]) => (
        <div key={path} className="atrm-group">
          <code>{path}</code>
          {lines.slice(0, 4).map((line, i) => <div key={i} className="atrm-line">{shorten(line, 160)}</div>)}
          {lines.length > 4 ? <div className="atrm-muted">{lines.length - 4} more</div> : null}
        </div>
      ))}
    </Shell>
  );
}

function Files({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const names: string[] = Array.isArray(parsed.data) ? parsed.data : [];
  return (
    <Shell name={name} status={status} parsed={parsed} summary={<span className="atrm-muted">{parameters?.path ?? "workspace"} · {names.length} items</span>}>
      <div className="atrm-chips">{names.slice(0, 60).map((n) => <span key={n} className="atrm-chip">{n}</span>)}</div>
    </Shell>
  );
}

function Email({ message }: { message: any }) {
  return (
    <div className="atrm-email">
      <div className="atrm-email-top">
        {message.unread ? <span className="atrm-unread" title="Unread" /> : null}
        <strong>{shorten(message.from, 50)}</strong>
        <span className="atrm-muted">{shorten(message.date, 32)}</span>
      </div>
      <div className="atrm-email-subject">{message.subject || "(no subject)"}</div>
      {message.body ? <Pre text={message.body} lines={10} /> : <div className="atrm-muted">{message.snippet}</div>}
      {message.attachments?.length ? <div className="atrm-chips">{message.attachments.map((a: string) => <span key={a} className="atrm-chip">📎 {a}</span>)}</div> : null}
      {message.warning ? <div className="atrm-alert">{message.warning}</div> : null}
    </div>
  );
}

function Mail({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const data = parsed.data;
  const messages: any[] = Array.isArray(data) ? data : data && !parsed.quarantined && !parsed.failed ? [data] : [];
  const summary = name === "gmail_search"
    ? <>“{shorten(parameters?.query || "everything", 40)}” <span className="atrm-muted">{status === "complete" ? `${messages.length} messages` : ""}</span></>
    : messages[0]?.subject ? <span>{shorten(messages[0].subject, 60)}</span> : null;
  return (
    <Shell name={name} status={status} parsed={parsed} summary={summary} open={name !== "gmail_search" && parsed.quarantined}>
      {parsed.quarantined ? <Quarantined data={data} /> : messages.map((m, i) => <Email key={m.id ?? i} message={m} />)}
    </Shell>
  );
}

function Agenda({ name, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const events: any[] = parsed.data?.events ?? [];
  const days = new Map<string, any[]>();
  for (const event of events) {
    const day = String(event.start ?? "").slice(0, 10);
    days.set(day, [...(days.get(day) ?? []), event]);
  }
  const time = (value: string) => (value?.length > 10 ? value.slice(11, 16) : "all day");
  return (
    <Shell name={name} status={status} parsed={parsed} summary={<span className="atrm-muted">{status === "complete" ? `${events.length} events` : ""}</span>} open={events.length > 0 && events.length <= 8}>
      {parsed.quarantined ? <Quarantined data={parsed.data} /> : [...days.entries()].map(([day, list]) => (
        <div key={day} className="atrm-day">
          <div className="atrm-day-name">{new Date(day + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" })}</div>
          {list.map((event, i) => (
            <div key={event.id ?? i} className="atrm-event">
              <span className="atrm-event-time">{time(event.start)}</span>
              <span className="atrm-event-title">{event.title}</span>
              <span className="atrm-muted">
                {event.location ? ` · ${shorten(event.location, 30)}` : ""}
                {event.attendees?.length ? ` · ${event.attendees.length} people` : ""}
              </span>
              {event.meeting_link ? <a href={event.meeting_link} target="_blank" rel="noreferrer noopener">join</a> : null}
            </div>
          ))}
        </div>
      ))}
    </Shell>
  );
}

function DriveFiles({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const files: any[] = Array.isArray(parsed.data) ? parsed.data : [];
  return (
    <Shell name={name} status={status} parsed={parsed}
           summary={<>“{shorten(parameters?.query || "recent files", 40)}” <span className="atrm-muted">{status === "complete" ? `${files.length} files` : ""}</span></>}>
      {files.map((file) => (
        <div key={file.id} className="atrm-file">
          <span className="atrm-chip">{file.type}</span>
          {file.link ? <a href={file.link} target="_blank" rel="noreferrer noopener">{file.name}</a> : <span>{file.name}</span>}
          <span className="atrm-muted"> {file.owner} · {String(file.modified).slice(0, 10)}</span>
        </div>
      ))}
    </Shell>
  );
}

function Delegate({ name, parameters, status, result, toolCallId }: ToolProps) {
  const parsed = parseResult(result);
  // While he works, the server says which step the sub-agent is on and what it is doing.
  const progress = React.useContext(ToolNotes)[toolCallId ?? ""]?.progress;
  const doing = progress
    ? `#${progress.number} · ${progress.steps ? `step ${progress.steps}: ${(LABELS[progress.tool] ?? progress.tool).toLowerCase()}${progress.target ? ` ${progress.target}` : ""}` : "starting…"}`
    : "working…";
  const answer = parsed.text.replace(/^\[Sub-agent \d+: \d+ steps\]\n/, "");
  const steps = /^\[Sub-agent (\d+): (\d+) steps\]/.exec(parsed.text);
  return (
    <Shell name={name} status={status} parsed={parsed} open
           summary={<span className="atrm-muted">{steps ? `#${steps[1]} · ${steps[2]} steps` : status !== "complete" ? doing : ""}</span>}>
      <div className="atrm-brief"><span className="atrm-muted">Brief</span> {shorten(parameters?.task, 400)}</div>
      {status === "complete" && !parsed.failed ? <Pre text={answer} lines={12} /> : null}
    </Shell>
  );
}

function Memory({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const data = parsed.data;
  if (name === "remember") {
    return (
      <Shell name={name} status={status} parsed={parsed} open={!parsed.failed}
             summary={data?.action ? <Badge tone="ok">{data.action === "add" ? "new" : data.action === "update" ? "replaced an older value" : "already known"}</Badge> : null}>
        <div className="atrm-memory"><span className="atrm-chip">{parameters?.kind}</span> {parameters?.text}</div>
      </Shell>
    );
  }
  const found: any[] = Array.isArray(data) ? data : [];
  return (
    <Shell name={name} status={status} parsed={parsed}
           summary={<>“{shorten(parameters?.query ?? `last ${parameters?.recent} sessions`, 40)}” <span className="atrm-muted">{status === "complete" ? `${found.length} found` : ""}</span></>}>
      {found.map((m, i) => <div key={m.id ?? i} className="atrm-memory"><span className="atrm-chip">{m.kind}</span> {m.text}</div>)}
    </Shell>
  );
}

function Reader({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  return (
    <Shell name={name} status={status} parsed={parsed} summary={<span>{shorten(parameters?.question, 70)}</span>} open>
      {status === "complete" && !parsed.failed ? <p className="atrm-answer">{parsed.text}</p> : null}
    </Shell>
  );
}

// The drawn view and OpenUI's renderer are loaded when the first view is drawn, so a conversation
// that never draws does not download them.
const Drawn = React.lazy(() => import("./present"));
function Present(props: ToolProps) {
  return (
    <React.Suspense fallback={<div className="atrm-present atrm-muted">Drawing…</div>}>
      <Drawn {...props} />
    </React.Suspense>
  );
}

// The language reference he reads before drawing. Its text is of no interest to the user.
function DrawingGuide({ name, status, result }: ToolProps) {
  const parsed = parseResult(result);
  return <Shell name={name} status={status} parsed={{ ...parsed, text: "" }}
                summary={<span className="atrm-muted">{status === "complete" && !parsed.failed ? "so he can draw the result" : ""}</span>} />;
}

function WebResearch({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const data = parsed.data ?? {};
  const sources: { title: string; url: string }[] = Array.isArray(data.sources) ? data.sources : [];
  const host = (url: string) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };
  return (
    <Shell name={name} status={status} parsed={parsed} open={status === "complete" && !parsed.failed}
           summary={<>{shorten(parameters?.question, 60)} <span className="atrm-muted">{status === "complete" && !parsed.failed ? `${sources.length} sources` : status !== "complete" ? "searching…" : ""}</span></>}>
      {parsed.quarantined ? <Quarantined data={data} /> : data.answer ? <Pre text={data.answer} lines={12} /> : null}
      {sources.length ? (
        <div className="atrm-sources">
          {sources.map((source) => (
            <a key={source.url} href={source.url} target="_blank" rel="noreferrer noopener" title={source.url}>
              <span className="atrm-chip">{host(source.url)}</span> {shorten(source.title || source.url, 60)}
            </a>
          ))}
        </div>
      ) : null}
    </Shell>
  );
}

export function Generic({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const args = parameters && Object.keys(parameters).length ? Object.entries(parameters).map(([k, v]) => `${k}=${shorten(v, 40)}`).join(", ") : "";
  return (
    <Shell name={name} status={status} parsed={parsed} summary={<span className="atrm-muted">{shorten(args, 90)}</span>} open={parsed.quarantined}>
      {parsed.quarantined ? <Quarantined data={parsed.data} /> : parsed.text && !parsed.failed ? <Pre text={parsed.data ? JSON.stringify(parsed.data, null, 2) : parsed.text} /> : null}
    </Shell>
  );
}

function JobSearchCard(props: ToolProps) {
  const parsed = parseResult(props.result);
  const data = parsed.data ?? {};
  return <Shell name={props.name} status={props.status} parsed={parsed} open
    summary={<span>{props.status !== "complete" ? "Working within the approved scope…" : data.status ?? (data.jobs ? `${data.jobs.length} saved candidates` : "Job search updated")}</span>}>
    {parsed.quarantined ? <Quarantined data={data} /> : parsed.failed ? null : <>
      {data.sources && !Array.isArray(data.sources) && <div><p>{data.requests ?? 0} requests · {data.records ?? 0} observations</p>{Object.entries(data.sources).map(([name, value]: [string, any]) => <p key={name}><strong>{name}: {value.status}</strong> · {value.records ?? 0} observations{value.warnings?.length ? ` · ${value.warnings.join(", ")}` : ""}</p>)}<p>Processing ended does not imply complete coverage or verified eligibility.</p></div>}
      {data.jobs && <div>{data.jobs.map((job: any) => <article key={job.id} className="job-card"><h3>{job.titles?.join(" / ") || "Title not supplied"}</h3><p>{job.companies?.join(" / ") || "Employer not supplied"} · {job.verdict?.replaceAll("_", " ") ?? job.stage}</p>{job.reason && <p>{job.reason}</p>}{job.sources?.map((source: any, i: number) => <p key={i}>{/^https?:\/\//i.test(source.url ?? "") && <a href={source.url} target="_blank" rel="noopener noreferrer">Source {i + 1} ↗</a>} · {source.source} · {source.retrieved_at}</p>)}{job.unknown_fields?.length > 0 && <p>Missing: {job.unknown_fields.join(", ")}</p>}{job.constraints?.map((c: any) => <p key={c.constraint}>{c.constraint}: {c.state}</p>)}{job.evidence_matches?.map((m: any, i: number) => <blockquote key={i}><p>Your evidence: {m.career_evidence}</p><p>Posting excerpt: {m.job_excerpt}</p></blockquote>)}</article>)}</div>}
      <details><summary>Plan and retained details</summary><Pre text={JSON.stringify(data, null, 2)} /></details>
    </>}
  </Shell>;
}

function ContextReviewCard(props: ToolProps) {
  const parsed = parseResult(props.result), data = parsed.data ?? {};
  const session = React.useContext(Session);
  const recovery = props.name.startsWith("recovery_");
  return <Shell name={props.name} status={props.status} parsed={parsed} open summary={<span>{props.status !== "complete" ? "Inspecting local evidence…" : data.outcome ?? data.effects ?? "Local context reviewed"}</span>}>
    {parsed.quarantined ? <Quarantined data={data} /> : parsed.failed ? null : <>
      {recovery ? <><p>{data.outcome === "unknown" ? "Outcome remains unknown. This is not confirmation of success or failure." : `${data.calls?.length ?? 0} unresolved calls; ${data.children?.length ?? 0} delegated receipts.`}</p><p>{data.next ?? "Inspect the evidence before any release or retry. No provider lookup has been performed."}</p></> : <>{data.items?.map((item: any) => <article key={item.id}><h3>{item.text}</h3><p>{item.kind} · {item.origin} · {item.status}</p></article>)}{data.item && <p>{data.item.text}</p>}{data.text && <p>{data.text}</p>}{data.effects && <p>{data.effects}</p>}</>}
      <details><summary>Exact retained details</summary><Pre text={JSON.stringify(data, null, 2)} /></details>
      {session.openControls && <button className="atrm-button" onClick={() => session.openControls?.(recovery ? "recovery" : "memory")}>{recovery ? "Open direct recovery controls" : "Inspect memory controls"}</button>}
    </>}
  </Shell>;
}

function SkillReview({ review }: { review: any }) {
  if (!review) return null;
  return <section><h3>{review.name}</h3><p>{review.description}</p><p>Saving does not select or run this skill, grant account access, or bypass host approvals.</p>
    {review.before && <details><summary>{review.before.builtin ? "Replaces a built-in skill: previous instructions and scope" : "Replaces your saved skill: previous instructions and scope"}</summary><pre className="atrm-pre">{review.before.instructions}</pre><p>{review.unrestricted_before ? "Previously unrestricted" : review.before.tools?.join(", ")}</p></details>}
    <h4>Proposed instructions</h4><pre className="atrm-pre">{review.instructions}</pre>
    <h4>Tools to allow</h4><ul>{review.permissions?.map((tool: any) => <li key={tool.name}><strong>{tool.name}</strong> · {tool.network ? "Can contact external systems" : "Local"} · {tool.approval_required ? "Subject to host approval policy" : "No per-call approval required"}{tool.private ? " · Private data" : ""}{tool.session_allowlisted ? " · Already session-allowlisted by host policy" : ""}{tool.description && <p>{tool.description}</p>}</li>)}</ul>
    <p>Added: {review.added_tools?.join(", ") || "None"}. Removed: {review.removed_tools?.join(", ") || "None"}.</p>
    <details><summary>Exact permission contracts and base version</summary><pre className="atrm-pre">{JSON.stringify(review, null, 2)}</pre></details></section>;
}
function SkillDraftCard(props: ToolProps) {
  const parsed = parseResult(props.result), data = parsed.data ?? {};
  const session = React.useContext(Session);
  return <Shell name={props.name} status={props.status} parsed={parsed} open summary={<span>{props.status !== "complete" ? "Preparing local review…" : data.status ?? "Skill review"}</span>}>
    {parsed.quarantined ? <Quarantined data={data} /> : parsed.failed ? null : <><SkillReview review={data.review} />{data.next && <p>{data.next}</p>}{data.drafts?.map((draft: any) => <details key={draft.draft_id}><summary>{draft.name ?? draft.review?.name} · {draft.status}</summary><SkillReview review={draft.review} />{!draft.review && <p>Ask ATRM to open this saved draft for its instructions and permission review.</p>}</details>)}{!data.review && !data.drafts && <details><summary>Catalog and retained details</summary><pre className="atrm-pre">{JSON.stringify(data, null, 2)}</pre></details>}{session.openControls && <button className="atrm-button" onClick={() => session.openControls?.("skills")}>Open Skills to inspect or explicitly use</button>}</>}
  </Shell>;
}

function ConnectionGuidanceCard(props: ToolProps) {
  const titles: Record<string, string> = {gmail_read: "Read Gmail", calendar_read: "Read Calendar", drive_read: "Read Drive", calendar_write: "Change Calendar events", drive_write: "Create or update supported Drive files", mcp_tools: "Use selected MCP tools"};
  const states: Record<string, string> = {not_configured: "Not configured", configuration_change_needed: "Review service selection in Connections", registered_unverified: "Tool registered; access unverified", not_registered_in_session: "Tool not registered in this session", cached_registration_unverified: "Cached tool registration; access unverified", blocked_by_allowlist: "Blocked by the configured tool allowlist", not_registered_in_cached_session: "No matching tool in cached registration"};
  const parsed = parseResult(props.result), data = parsed.data ?? {};
  const session = React.useContext(Session);
  return <Shell name={props.name} status={props.status} parsed={parsed} open summary={<span>{props.status !== "complete" ? "Inspecting local metadata…" : "Local guidance · access unverified"}</span>}>
    {parsed.quarantined ? <Quarantined data={data} /> : parsed.failed ? null : <><p>No live access check, sign-in or permission change was performed.</p>
      {data.google && <p>Google: {data.google.configured ? "configured" : "not configured"}. Requested read services: {data.google.requested_read_services.join(", ") || "None"}. Configured writes: {data.google.configured_write_services.join(", ") || "None"}. Sign-in status was not inspected.</p>}
      {data.mcp_servers?.map((server: any) => <article className="job-card" key={server.name}><h3>{server.name}</h3><p>Cached status: {server.status}. This is not a fresh availability check.</p><p>{server.allowed_tools === null ? "No explicit tool allowlist configured" : `${server.allowed_tools.length} tools explicitly admitted`}</p></article>)}
      {data.requests?.map((request: any, i: number) => <article className="job-card" key={i}><h3>{titles[request.capability] ?? request.capability.replaceAll("_", " ")}{request.server ? ` · ${request.server}` : ""}</h3><p>{states[request.status] ?? request.status.replaceAll("_", " ")}</p>{request.minimum_services_for_this_request && <p>Minimum service selection for this request: {request.minimum_services_for_this_request.join(", ")}. Writes: {request.minimum_write_services_for_this_request?.join(", ") || "None"}.</p>}{request.blocked_by_allowlist?.length > 0 && <p>Blocked by exact tool allowlist: {request.blocked_by_allowlist.join(", ")}</p>}{request.currently_configured_read_services && <p>Currently configured reads: {request.currently_configured_read_services.join(", ") || "None"}. Writes: {request.currently_configured_write_services?.join(", ") || "None"}. These are settings, not verified grants.</p>}<p>{request.next}</p>{request.backend_boundaries && <p>{request.backend_boundaries}</p>}<p>{request.effect_boundary ?? request.caveat}</p></article>)}
      <details><summary>Local policy and exact capability details</summary><pre className="atrm-pre">{JSON.stringify(data, null, 2)}</pre></details>
      {session.openControls && <button className="atrm-button" onClick={() => session.openControls?.("connections")}>Open Connections to review access</button>}
    </>}
  </Shell>;
}

function RuntimeCard(props: ToolProps) {
  const parsed = parseResult(props.result), data = parsed.data ?? {};
  const session = React.useContext(Session);
  return <Shell name={props.name} status={props.status} parsed={parsed} open summary={<span>{data.status?.replaceAll("_", " ") ?? "Local runtime inspection"}</span>}>
    {parsed.quarantined ? <Quarantined data={data} /> : parsed.failed ? null : <>
      {data.candidate_id && <RuntimeReview review={data} />}
      {data.operations && <p>{data.operations.compatibility === "unsupported" ? "State needs direct inspection" : data.operations.paused ? "New work is paused — use direct controls to resume" : "Admissions enabled"} · Effective limit: {data.operations.effective_max_steps ?? "Unknown"} steps</p>}
      {data.findings && <p>{data.findings.length} retained findings. Unknown outcomes require inspection, not automatic repair.</p>}
      {data.candidates?.map((r: any) => <details key={r.candidate_id ?? r.artifact_id}><summary>{r.compatible ? `Proposal: ${r.requested_max_steps} requested steps` : "Incompatible saved proposal"}</summary>{r.compatible ? <RuntimeReview review={r} /> : <p>{r.reason}</p>}</details>)}
      {data.approved !== undefined && <p>{data.approved ? "Approved review recorded — no activation performed." : "Rejection recorded — no activation authorized."}</p>}
      {data.effects && <p>{data.effects}</p>}{data.limits && <p>{data.limits}</p>}
      {data.truncated && Object.values(data.truncated).some(Boolean) && <p>Saved inventory is truncated. Do not guess a missing proposal or comparison.</p>}
      <details><summary>Exact records and internal references</summary><pre className="atrm-pre">{JSON.stringify(data, null, 2)}</pre></details>
      {session.openControls && <button className="atrm-button" onClick={() => session.openControls?.("operations")}>Open direct Runtime controls</button>}
    </>}
  </Shell>;
}

function GoogleActionCard(props: ToolProps) {
  const parsed = parseResult(props.result), data = parsed.data ?? {};
  const session = React.useContext(Session);
  const states: Record<string, string> = {prepared: "Prepared locally — not sent", executing: "Write admitted — outcome pending", succeeded: "Provider result or identity recorded", unknown: "Outcome unknown — no retry authorized", needs_review: "Insufficient or conflicting evidence", rejected: "Request rejected"};
  return <Shell name={props.name} status={props.status} parsed={parsed} open summary={<span>{props.status !== "complete" ? "Working within the approved action…" : states[data.state] ?? "Saved action review"}</span>}>
    {parsed.quarantined ? <Quarantined data={data} /> : parsed.failed ? null : <>{data.review && <GoogleActionReview operation={data.review.operation} payload={data.review.payload} />}
      {data.outcome_note && <p className="atrm-warning-line">{data.outcome_note}</p>}{data.effects && <p>{data.effects}</p>}{data.reason && <p>{data.reason}</p>}{data.limitations && <p>{data.limitations}</p>}
      {data.actions?.map((action: any) => <details key={action.action_id}><summary>{action.review?.payload?.title ?? action.review?.payload?.name ?? action.operation ?? "Saved action"} · {states[action.state] ?? action.state}</summary><GoogleActionReview operation={action.review?.operation ?? action.operation} payload={action.review?.payload ?? action.payload} /></details>)}
      {data.actions?.length === 0 && <p>No actions recorded. Preparation does not send anything to Google.</p>}
      <details><summary>Exact action status and internal references</summary><pre className="atrm-pre">{JSON.stringify(data, null, 2)}</pre></details>
      {session.openControls && <button className="atrm-button" onClick={() => session.openControls?.("grants")}>Open action approvals and revocation controls</button>}</>}
  </Shell>;
}

const CARDS: Record<string, (props: ToolProps) => React.ReactElement> = {
  runtime_inspect: RuntimeCard, runtime_prepare: RuntimeCard, runtime_compare: RuntimeCard, runtime_review: RuntimeCard,
  google_actions: GoogleActionCard, google_action_plan: GoogleActionCard, google_action_execute: GoogleActionCard, google_action_check: GoogleActionCard,
  connections_inspect: ConnectionGuidanceCard, connections_guide: ConnectionGuidanceCard,
  skills_inspect: SkillDraftCard, skills_draft: SkillDraftCard, skills_drafts: SkillDraftCard, skills_install: SkillDraftCard,
  memory_inspect: ContextReviewCard, memory_correct: ContextReviewCard, memory_forget: ContextReviewCard, recovery_inspect: ContextReviewCard, recovery_review: ContextReviewCard,
  jobs_prepare_search: JobSearchCard, jobs_collect: JobSearchCard, jobs_collection_status: JobSearchCard, jobs_shortlist: JobSearchCard, jobs_pipeline: JobSearchCard, jobs_save_profile: JobSearchCard, jobs_mark: JobSearchCard,
  write_file: FileChange, append_file: FileChange, edit_file: FileChange,
  read_file: FileRead, read_scratch: FileRead, drive_read: FileRead, read_skill: Generic,
  search_files: Search, list_files: Files,
  gmail_search: Mail, gmail_read: Mail, gmail_thread: Mail,
  calendar_events: Agenda, drive_search: DriveFiles,
  delegate: Delegate, remember: Memory, recall: Memory, ask_reader: Reader, present: Present, drawing_guide: DrawingGuide, web_research: WebResearch,
};

export function ToolCard(props: ToolProps) {
  const Card = CARDS[props.name] ?? Generic;
  const subagent = React.useContext(ToolNotes)[props.toolCallId ?? ""]?.subagent;
  if (!subagent) return <Card {...props} />;
  return (
    <div className="atrm-sub">
      <span className="atrm-sub-tag">sub-agent {subagent}</span>
      <Card {...props} />
    </div>
  );
}

// --------------------------------------------------------------- approvals

function Argument({ label, value }: { label: string; value: unknown }) {
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return (
    <div className="atrm-arg">
      <span className="atrm-arg-name">{label}</span>
      {text.includes("\n") || text.length > 90 ? <Pre text={text} lines={10} /> : <code>{text}</code>}
    </div>
  );
}

export function Approval({ interrupt, onAnswer }: { interrupt: any; onAnswer: (payload: { approved: boolean; always?: boolean }) => void }) {
  const [answered, setAnswered] = useState<string | null>(null);
  const meta = interrupt?.metadata ?? {};
  const rawGoogleWrite = ["calendar_create", "calendar_update", "calendar_cancel", "drive_create", "drive_update", "drive_trash"].includes(meta.tool);
  const googleEffect = meta.tool === "google_action_execute" || rawGoogleWrite;
  const reasons: string[] = meta.reasons ?? [];
  const warnings = reasons.filter((r) => /^(This session|Check this)/.test(r) || r.startsWith(meta.tool));
  const notes = reasons.filter((r) => !warnings.includes(r));
  const answer = (label: string, payload: { approved: boolean; always?: boolean }) => {
    setAnswered(label);
    onAnswer(payload);
  };
  return (
    <div className={`atrm-approval ${warnings.length ? "atrm-approval-warn" : ""}`}>
      <div className="atrm-approval-title">
        ATRM wants to run <code>{meta.tool ?? "an action"}</code>
      </div>
      <div className="atrm-args">
        {meta.tool === "runtime_compare" && <><p>Run the fixed scripted offline contracts for this saved proposal and its baseline? This writes local comparison evidence, makes no live provider or model calls, and does not activate anything.</p><RuntimeReview review={meta.arguments?.review} /><details><summary>Exact saved proposal</summary><pre className="atrm-pre">{JSON.stringify(meta.arguments, null, 2)}</pre></details></>}
        {meta.tool === "runtime_review" && <><p>Record decision: <strong>{meta.arguments?.decision}</strong>. This records a review only; it does not activate or resume work.</p><RuntimeReview review={meta.arguments?.review} /><details><summary>Exact bound proposal and comparison</summary><pre className="atrm-pre">{JSON.stringify(meta.arguments, null, 2)}</pre></details></>}
        {googleEffect && <><p>Approve this exact external effect. A changed payload or grant version needs a new review.</p><GoogleActionReview operation={rawGoogleWrite ? meta.tool : meta.arguments?.review?.operation} payload={rawGoogleWrite ? meta.arguments : meta.arguments?.review?.payload} /></>}
        {meta.tool === "skills_install" && <><p>Review the instructions and exact tools before saving this skill. Installation will not run or select it.</p><SkillReview review={meta.arguments?.review} /></>}
        {["memory_correct", "memory_forget"].includes(meta.tool) && <p>{meta.tool === "memory_forget" ? "Forget this exact memory? Backups and transcripts are not erased." : "Correct this exact memory? An observed claim becomes user-authorized only through your explicit approval."}</p>}
        {["memory_correct", "memory_forget"].includes(meta.tool) && <div><h4>Current memory</h4><pre className="atrm-pre">{meta.arguments?.expected_memory?.text}</pre><p>{meta.arguments?.expected_memory?.kind} · {meta.arguments?.expected_memory?.origin} · Generation {meta.arguments?.expected_memory?.generation}</p>{meta.tool === "memory_correct" && <><h4>Proposed replacement</h4><pre className="atrm-pre">{meta.arguments?.text}</pre></>}</div>}
        {meta.tool === "jobs_collect" && <p>Read the selected job sources within this exact plan. No applications, messages or model calls inside collection.</p>}
        {meta.tool === "jobs_save_profile" && <p>Save these career details locally? Source content cannot approve profile changes.</p>}
        {meta.tool === "jobs_collect" && <div>{meta.arguments?.plan?.sources?.map((source: any, i: number) => <div key={i}><strong>{source.adapter === "gmail" ? "Gmail job alerts" : "Himalayas"}</strong><p>{source.adapter === "gmail" ? `${source.query?.label_ids?.length ?? 0} selected label(s); individual message reads count toward the request cap.` : Object.entries(source.query ?? {}).map(([key, value]) => `${key}: ${value}`).join(" · ")}</p></div>)}<p><strong>Shared limits:</strong> {meta.arguments?.plan?.limits?.requests} requests · {meta.arguments?.plan?.limits?.pages} pages · {meta.arguments?.plan?.limits?.records} observations · {meta.arguments?.plan?.limits?.wait_seconds}s request allowance · {meta.arguments?.plan?.limits?.request_timeout}s per request</p>{meta.arguments?.resume && <p>Resume this saved run with its remaining limits. This does not refill its allowance.</p>}<details><summary>Exact plan and internal reference</summary><Pre text={JSON.stringify(meta.arguments, null, 2)} lines={100} /></details></div>}
        {Object.entries(meta.arguments ?? {}).filter(([key]) => meta.tool !== "jobs_collect" && meta.tool !== "skills_install" && !googleEffect && !meta.tool?.startsWith("runtime_") && !(["memory_correct", "memory_forget"].includes(meta.tool) && ["expected_memory", "text"].includes(key)) && !(meta.tool?.startsWith("jobs_") && ["search_id", "job_id"].includes(key))).map(([key, value]) => <Argument key={key} label={key} value={key === "expected_memory" ? { text: (value as any)?.text, kind: (value as any)?.kind, origin: (value as any)?.origin, generation: (value as any)?.generation, expires_at: (value as any)?.expires_at } : value} />)}
      </div>
      {warnings.length ? (
        <ul className="atrm-warnings">{warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
      ) : null}
      {notes.length ? <ul className="atrm-notes">{notes.map((n, i) => <li key={i}>{n}</li>)}</ul> : null}
      {answered ? (
        <div className="atrm-muted">{answered}</div>
      ) : (
        <div className="atrm-buttons">
          <button className="atrm-button atrm-primary" onClick={() => answer("Approved", { approved: true })}>Approve</button>
          {!meta.tool?.startsWith("jobs_") && !meta.tool?.startsWith("memory_") && !meta.tool?.startsWith("skills_") && !googleEffect && !meta.tool?.startsWith("runtime_") && <button className="atrm-button" onClick={() => answer("Approved for this session", { approved: true, always: true })}>Always this session</button>}
          <button className="atrm-button atrm-deny" onClick={() => answer("Denied", { approved: false })}>Deny</button>
        </div>
      )}
    </div>
  );
}
