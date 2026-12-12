// The record of every action that could change or send something, and what was decided.
import { useEffect, useMemo, useState } from "react";

type Call = (path: string, method?: string, body?: unknown) => Promise<any>;
type Entry = { time: string; session: string; tool: string; decision: string; after_outside_content: string | null; warnings: string[]; arguments?: string };
type Filter = "all" | "ran" | "refused";

export function Activity({ call, stamp }: { call: Call; stamp: unknown }) {
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [count, setCount] = useState(100);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    call(`/api/actions?count=${count}`).then(data => { if (current) { setEntries(data.actions ?? []); setError(""); } })
      .catch(e => { if (current) setError(e.message ?? String(e)); });
    return () => { current = false; };
  }, [call, count, stamp]);
  const refused = (e: Entry) => !e.decision.startsWith("ran");
  const shown = useMemo(() => (entries ?? []).filter(e =>
    (filter === "all" || (filter === "refused") === refused(e)) &&
    (!query.trim() || `${e.tool} ${e.decision} ${e.arguments ?? ""}`.toLowerCase().includes(query.trim().toLowerCase()))), [entries, filter, query]);
  return (
    <section>
      <div className="atrm-muted atrm-lead">Every action that could change or send something, and what was decided.</div>
      <div className="act-bar">
        <div className="set-choice" role="radiogroup" aria-label="Show">
          {([["all", "All"], ["ran", "Ran"], ["refused", "Not run"]] as [Filter, string][]).map(([id, label]) => (
            <button key={id} role="radio" aria-checked={filter === id} className={`set-choice-item ${filter === id ? "set-choice-on" : ""}`} onClick={() => setFilter(id)}>{label}</button>
          ))}
        </div>
        <input className="act-search" placeholder="Search actions" aria-label="Search actions" value={query} onChange={e => setQuery(e.target.value)} />
      </div>
      {error ? <div className="atrm-alert" role="alert">{error}</div> : null}
      {entries === null && !error ? <div className="atrm-muted">Loading…</div> : null}
      {shown.map((a, i) => (
        <details key={`${a.time}-${i}`} className={`act-entry ${refused(a) ? "act-refused" : ""}`}>
          <summary>
            <span className="act-dot" aria-hidden="true" />
            <code>{a.tool}</code>
            <span className="act-decision">{a.decision}</span>
            <span className="atrm-muted act-time">{a.time.slice(5, 16)}</span>
          </summary>
          <div className="act-more">
            {a.after_outside_content ? <div className="atrm-warning-line">After outside content was read: {a.after_outside_content}</div> : null}
            {a.warnings.map((w, j) => <div key={j} className="atrm-warning-line">{w}</div>)}
            {a.arguments ? <pre>{pretty(a.arguments)}</pre> : null}
            <div className="atrm-muted">Session {a.session || "unknown"} · {a.time}</div>
          </div>
        </details>
      ))}
      {entries && shown.length === 0 ? <div className="atrm-muted">{entries.length ? "No action matches that." : "No action has changed or sent anything yet."}</div> : null}
      {entries && entries.length >= count && count < 1000 ? <button className="atrm-link act-more-button" onClick={() => setCount(Math.min(count * 5, 1000))}>Show older actions</button> : null}
    </section>
  );
}

function pretty(text: string) {
  try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text; }
}
