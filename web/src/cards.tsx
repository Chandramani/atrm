// The cards Son of Anton's tool calls are drawn as. Each takes the tool's arguments and its
// result and shows them as the thing they are: a file, a search, an inbox, a day's agenda.

import { Renderer } from "@openuidev/react-lang";
import React, { useState } from "react";

import { library } from "./library";
import { firstLines, parseResult, type Parsed, shorten } from "./parse";

type Status = "inProgress" | "executing" | "complete";
export type ToolProps = { name: string; parameters: any; status: Status; result: string | undefined; toolCallId?: string };

// What the server says about each tool call, by id: whether a sub-agent made it, and so on.
export const ToolNotes = React.createContext<Record<string, { subagent?: number | null; note?: string }>>({});

// What a drawn interface needs from the page: whether the session has read outside content, and
// how to send a follow-up question on the user's behalf.
export const Session = React.createContext<{ outside: string | null; ask: (text: string) => void }>({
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
  gmail_search: "Searched Gmail",
  gmail_read: "Read an email",
  gmail_thread: "Read a conversation",
  calendar_events: "Checked the calendar",
  calendar_list: "Listed calendars",
  drive_search: "Searched Drive",
  drive_read: "Read a Drive file",
};

function Badge({ tone, children }: { tone: "warn" | "info" | "bad" | "ok"; children: React.ReactNode }) {
  return <span className={`soa-badge soa-${tone}`}>{children}</span>;
}

function Shell({
  name, status, parsed, summary, children, open = false,
}: {
  name: string; status: Status; parsed: Parsed; summary?: React.ReactNode; children?: React.ReactNode; open?: boolean;
}) {
  const [expanded, setExpanded] = useState(open);
  const working = status !== "complete";
  return (
    <div className={`soa-card ${parsed.failed ? "soa-card-bad" : ""}`}>
      <button className="soa-card-head" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
        <span className={`soa-dot ${working ? "soa-dot-live" : parsed.failed ? "soa-dot-bad" : "soa-dot-done"}`} />
        <span className="soa-card-title">{LABELS[name] ?? name.replace(/__/g, " · ")}</span>
        {summary ? <span className="soa-card-summary">{summary}</span> : null}
        <span className="soa-card-badges">
          {parsed.outside ? <Badge tone="warn">outside content</Badge> : null}
          {parsed.quarantined ? <Badge tone="info">read in quarantine</Badge> : null}
          {parsed.offloaded ? <Badge tone="info">saved to scratchpad</Badge> : null}
          {parsed.failed ? <Badge tone="bad">not run</Badge> : null}
        </span>
        {children ? <span className="soa-chevron">{expanded ? "▾" : "▸"}</span> : null}
      </button>
      {parsed.failed ? <div className="soa-error">{parsed.error}</div> : null}
      {expanded && children ? <div className="soa-card-body">{children}</div> : null}
    </div>
  );
}

function Pre({ text, lines = 14 }: { text: string; lines?: number }) {
  const { shown, more } = firstLines(text, lines);
  return (
    <>
      <pre className="soa-pre">{shown}</pre>
      {more ? <div className="soa-muted">{more} more lines</div> : null}
    </>
  );
}

function Quarantined({ data }: { data: any }) {
  return (
    <div className="soa-quarantine">
      <p>{data.summary}</p>
      {data.facts?.length ? (
        <ul>{data.facts.map((fact: string, i: number) => <li key={i}>{fact}</li>)}</ul>
      ) : null}
      {data.asks_the_reader_to?.length ? (
        <div className="soa-alert">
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
        <div className="soa-diff">
          <pre className="soa-pre soa-removed">{parameters?.old_text}</pre>
          <pre className="soa-pre soa-added">{parameters?.new_text}</pre>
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
           summary={<><code>{parameters?.path ?? parameters?.name ?? data?.name}</code>{data?.lines ? <span className="soa-muted"> lines {data.lines}</span> : null}</>}>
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
           summary={<>“{shorten(parameters?.query, 40)}” <span className="soa-muted">{status === "complete" ? `${matches.length} matches in ${groups.size} files` : ""}</span></>}>
      {[...groups.entries()].slice(0, 12).map(([path, lines]) => (
        <div key={path} className="soa-group">
          <code>{path}</code>
          {lines.slice(0, 4).map((line, i) => <div key={i} className="soa-line">{shorten(line, 160)}</div>)}
          {lines.length > 4 ? <div className="soa-muted">{lines.length - 4} more</div> : null}
        </div>
      ))}
    </Shell>
  );
}

function Files({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const names: string[] = Array.isArray(parsed.data) ? parsed.data : [];
  return (
    <Shell name={name} status={status} parsed={parsed} summary={<span className="soa-muted">{parameters?.path ?? "workspace"} · {names.length} items</span>}>
      <div className="soa-chips">{names.slice(0, 60).map((n) => <span key={n} className="soa-chip">{n}</span>)}</div>
    </Shell>
  );
}

function Email({ message }: { message: any }) {
  return (
    <div className="soa-email">
      <div className="soa-email-top">
        {message.unread ? <span className="soa-unread" title="Unread" /> : null}
        <strong>{shorten(message.from, 50)}</strong>
        <span className="soa-muted">{shorten(message.date, 32)}</span>
      </div>
      <div className="soa-email-subject">{message.subject || "(no subject)"}</div>
      {message.body ? <Pre text={message.body} lines={10} /> : <div className="soa-muted">{message.snippet}</div>}
      {message.attachments?.length ? <div className="soa-chips">{message.attachments.map((a: string) => <span key={a} className="soa-chip">📎 {a}</span>)}</div> : null}
      {message.warning ? <div className="soa-alert">{message.warning}</div> : null}
    </div>
  );
}

function Mail({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const data = parsed.data;
  const messages: any[] = Array.isArray(data) ? data : data && !parsed.quarantined && !parsed.failed ? [data] : [];
  const summary = name === "gmail_search"
    ? <>“{shorten(parameters?.query || "everything", 40)}” <span className="soa-muted">{status === "complete" ? `${messages.length} messages` : ""}</span></>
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
    <Shell name={name} status={status} parsed={parsed} summary={<span className="soa-muted">{status === "complete" ? `${events.length} events` : ""}</span>} open={events.length > 0 && events.length <= 8}>
      {parsed.quarantined ? <Quarantined data={parsed.data} /> : [...days.entries()].map(([day, list]) => (
        <div key={day} className="soa-day">
          <div className="soa-day-name">{new Date(day + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" })}</div>
          {list.map((event, i) => (
            <div key={event.id ?? i} className="soa-event">
              <span className="soa-event-time">{time(event.start)}</span>
              <span className="soa-event-title">{event.title}</span>
              <span className="soa-muted">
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
           summary={<>“{shorten(parameters?.query || "recent files", 40)}” <span className="soa-muted">{status === "complete" ? `${files.length} files` : ""}</span></>}>
      {files.map((file) => (
        <div key={file.id} className="soa-file">
          <span className="soa-chip">{file.type}</span>
          {file.link ? <a href={file.link} target="_blank" rel="noreferrer noopener">{file.name}</a> : <span>{file.name}</span>}
          <span className="soa-muted"> {file.owner} · {String(file.modified).slice(0, 10)}</span>
        </div>
      ))}
    </Shell>
  );
}

function Delegate({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const answer = parsed.text.replace(/^\[Sub-agent \d+: \d+ steps\]\n/, "");
  const steps = /^\[Sub-agent (\d+): (\d+) steps\]/.exec(parsed.text);
  return (
    <Shell name={name} status={status} parsed={parsed} open
           summary={<span className="soa-muted">{steps ? `#${steps[1]} · ${steps[2]} steps` : status !== "complete" ? "working…" : ""}</span>}>
      <div className="soa-brief"><span className="soa-muted">Brief</span> {shorten(parameters?.task, 400)}</div>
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
        <div className="soa-memory"><span className="soa-chip">{parameters?.kind}</span> {parameters?.text}</div>
      </Shell>
    );
  }
  const found: any[] = Array.isArray(data) ? data : [];
  return (
    <Shell name={name} status={status} parsed={parsed}
           summary={<>“{shorten(parameters?.query ?? `last ${parameters?.recent} sessions`, 40)}” <span className="soa-muted">{status === "complete" ? `${found.length} found` : ""}</span></>}>
      {found.map((m, i) => <div key={m.id ?? i} className="soa-memory"><span className="soa-chip">{m.kind}</span> {m.text}</div>)}
    </Shell>
  );
}

function Reader({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  return (
    <Shell name={name} status={status} parsed={parsed} summary={<span>{shorten(parameters?.question, 70)}</span>} open>
      {status === "complete" && !parsed.failed ? <p className="soa-answer">{parsed.text}</p> : null}
    </Shell>
  );
}

// An interface the model wrote in OpenUI Lang, drawn from a fixed set of components. It can show
// things and suggest a next question. It cannot act: a control that asks him to do something only
// sends a message, which then goes through the same approvals as anything typed.
function Present({ parameters, status }: ToolProps) {
  const { outside, ask } = React.useContext(Session);
  const [notice, setNotice] = useState("");
  const [broken, setBroken] = useState(false);
  const [source, setSource] = useState(false);
  const program: string = parameters?.ui ?? "";

  const onAction = (event: any) => {
    if (outside) {
      // After outside content, what is drawn may have been shaped by it. Its controls do nothing.
      setNotice("Controls in this view are switched off, because this session has read content from outside.");
      return;
    }
    if (event?.type === "continue_conversation" && event.humanFriendlyMessage) {
      ask(String(event.humanFriendlyMessage).slice(0, 500));
    } else if (event?.type === "open_url" && event.params?.url) {
      const url = String(event.params.url);
      if (/^https?:\/\//i.test(url) && window.confirm(`Open this address in a new tab?\n\n${url}`)) {
        window.open(url, "_blank", "noopener,noreferrer");
      }
    }
  };

  return (
    <div className="soa-present">
      {broken ? (
        <pre className="soa-pre">{program}</pre>
      ) : (
        <Renderer response={program} library={library} isStreaming={status !== "complete"} onAction={onAction}
                  onError={(errors: any[]) => { if (status === "complete" && errors?.length && !program.includes("root")) setBroken(true); }} />
      )}
      <div className="soa-present-foot">
        <span>{broken ? "He tried to draw this view, but the program was not valid, so it is shown as written." : "Drawn by Son of Anton with OpenUI"}</span>
        {broken ? null : <button className="soa-link" onClick={() => setSource(!source)}>{source ? "Hide source" : "Show source"}</button>}
      </div>
      {source && !broken ? <pre className="soa-pre">{program}</pre> : null}
      {outside ? <div className="soa-present-note">Drawn after reading outside content. It is for reading only.</div> : null}
      {notice ? <div className="soa-alert">{notice}</div> : null}
    </div>
  );
}

function WebResearch({ name, parameters, status, result }: ToolProps) {
  const parsed = parseResult(result);
  const data = parsed.data ?? {};
  const sources: { title: string; url: string }[] = Array.isArray(data.sources) ? data.sources : [];
  const host = (url: string) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };
  return (
    <Shell name={name} status={status} parsed={parsed} open={status === "complete" && !parsed.failed}
           summary={<>{shorten(parameters?.question, 60)} <span className="soa-muted">{status === "complete" && !parsed.failed ? `${sources.length} sources` : status !== "complete" ? "searching…" : ""}</span></>}>
      {parsed.quarantined ? <Quarantined data={data} /> : data.answer ? <Pre text={data.answer} lines={12} /> : null}
      {sources.length ? (
        <div className="soa-sources">
          {sources.map((source) => (
            <a key={source.url} href={source.url} target="_blank" rel="noreferrer noopener" title={source.url}>
              <span className="soa-chip">{host(source.url)}</span> {shorten(source.title || source.url, 60)}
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
    <Shell name={name} status={status} parsed={parsed} summary={<span className="soa-muted">{shorten(args, 90)}</span>} open={parsed.quarantined}>
      {parsed.quarantined ? <Quarantined data={parsed.data} /> : parsed.text && !parsed.failed ? <Pre text={parsed.data ? JSON.stringify(parsed.data, null, 2) : parsed.text} /> : null}
    </Shell>
  );
}

const CARDS: Record<string, (props: ToolProps) => React.ReactElement> = {
  write_file: FileChange, append_file: FileChange, edit_file: FileChange,
  read_file: FileRead, read_scratch: FileRead, drive_read: FileRead, read_skill: Generic,
  search_files: Search, list_files: Files,
  gmail_search: Mail, gmail_read: Mail, gmail_thread: Mail,
  calendar_events: Agenda, drive_search: DriveFiles,
  delegate: Delegate, remember: Memory, recall: Memory, ask_reader: Reader, present: Present, web_research: WebResearch,
};

export function ToolCard(props: ToolProps) {
  const Card = CARDS[props.name] ?? Generic;
  const subagent = React.useContext(ToolNotes)[props.toolCallId ?? ""]?.subagent;
  if (!subagent) return <Card {...props} />;
  return (
    <div className="soa-sub">
      <span className="soa-sub-tag">sub-agent {subagent}</span>
      <Card {...props} />
    </div>
  );
}

// --------------------------------------------------------------- approvals

function Argument({ label, value }: { label: string; value: unknown }) {
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return (
    <div className="soa-arg">
      <span className="soa-arg-name">{label}</span>
      {text.includes("\n") || text.length > 90 ? <Pre text={text} lines={10} /> : <code>{text}</code>}
    </div>
  );
}

export function Approval({ interrupt, onAnswer }: { interrupt: any; onAnswer: (payload: { approved: boolean; always?: boolean }) => void }) {
  const [answered, setAnswered] = useState<string | null>(null);
  const meta = interrupt?.metadata ?? {};
  const reasons: string[] = meta.reasons ?? [];
  const warnings = reasons.filter((r) => /^(This session|Check this)/.test(r) || r.startsWith(meta.tool));
  const notes = reasons.filter((r) => !warnings.includes(r));
  const answer = (label: string, payload: { approved: boolean; always?: boolean }) => {
    setAnswered(label);
    onAnswer(payload);
  };
  return (
    <div className={`soa-approval ${warnings.length ? "soa-approval-warn" : ""}`}>
      <div className="soa-approval-title">
        Son of Anton wants to run <code>{meta.tool ?? "an action"}</code>
      </div>
      <div className="soa-args">
        {Object.entries(meta.arguments ?? {}).map(([key, value]) => <Argument key={key} label={key} value={value} />)}
      </div>
      {warnings.length ? (
        <ul className="soa-warnings">{warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
      ) : null}
      {notes.length ? <ul className="soa-notes">{notes.map((n, i) => <li key={i}>{n}</li>)}</ul> : null}
      {answered ? (
        <div className="soa-muted">{answered}</div>
      ) : (
        <div className="soa-buttons">
          <button className="soa-button soa-primary" onClick={() => answer("Approved", { approved: true })}>Approve</button>
          <button className="soa-button" onClick={() => answer("Approved for this session", { approved: true, always: true })}>Always this session</button>
          <button className="soa-button soa-deny" onClick={() => answer("Denied", { approved: false })}>Deny</button>
        </div>
      )}
    </div>
  );
}
