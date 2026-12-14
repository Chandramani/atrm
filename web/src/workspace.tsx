import { RuntimeReview } from "./runtime-review";
import { useEffect, useState } from "react";
import { GoogleActionReview } from "./action-review";

type Call = (path: string, method?: string, body?: unknown) => Promise<any>;
type Area = "jobs" | "memory" | "operations" | "recovery" | "grants";
type Field = { key: string; label: string; type?: "number" | "textarea" | "checkbox"; options?: string[]; optional?: boolean; placeholder?: string };
type Action = { key: string; label: string; description: string; fields?: Field[]; confirm?: string };
const file: Field = { key: "file", label: "Workspace file", placeholder: "career.json" };
const id: Field = { key: "id", label: "Receipt or action ID" };
const steps: Field = { key: "max_steps", label: "Maximum steps", type: "number" };
const limit: Field = { key: "limit", label: "Maximum jobs", type: "number", optional: true };
const run: Field = { key: "run", label: "Collection run ID" };
const stages = ["new", "interested", "rejected", "applied", "interview", "closed"];
const ACTIONS: Record<Area, Action[]> = {
  jobs: [
    { key: "shortlist", label: "Build shortlist", description: "Rank saved jobs using your profile. No new collection or applications.", fields: [limit] },
    { key: "profile", label: "Set career profile", description: "Load your career preferences from a JSON file in your workspace.", fields: [file] },
    { key: "import", label: "Import jobs", description: "Import a saved source snapshot from your workspace.", fields: [file] },
    { key: "export", label: "Export & verify", description: "Save a shortlist and retain proof of its exact contents.", fields: [file, limit] },
    { key: "verification", label: "Check export", description: "Compare a retained receipt with the current exported file.", fields: [id] },
    { key: "mark", label: "Update job stage", description: "Record your decision locally. This never submits an application.", fields: [id, { key: "stage", label: "Stage", options: stages }, { key: "reason", label: "Reason", type: "textarea" }] },
    { key: "collect", label: "Collect sources", description: "Preview a saved plan first. Enable live collection only when ready to contact the configured sources.", fields: [file, run, { key: "live", label: "Allow live source requests", type: "checkbox" }, { key: "resume", label: "Resume the existing run", type: "checkbox" }], confirm: "Run this collection plan? Live requests, if enabled, use your configured source access." },
    { key: "collection-status", label: "Collection progress", description: "Read a saved checkpoint without contacting any source.", fields: [run] },
  ],
  memory: [
    { key: "remember", label: "Add memory", description: "Explicitly save something you want ATRM to retain between conversations.", fields: [{ key: "kind", label: "Kind", options: ["fact", "procedure", "episode"] }, { key: "text", label: "What to remember", type: "textarea" }, { key: "key", label: "Topic key", optional: true }, { key: "expires_at", label: "Expiry (ISO date/time, facts only)", optional: true }] },
    { key: "correct", label: "Correct memory", description: "Replace an active memory with a corrected value. Observed facts are promoted only by your explicit correction.", fields: [id, { key: "text", label: "Corrected text", type: "textarea" }] },
    { key: "history", label: "Topic history", description: "Inspect retained versions of a topic.", fields: [{ key: "key", label: "Topic key" }] },
    { key: "forget", label: "Forget memory", description: "Remove this record from active memory.", fields: [id], confirm: "Forget this memory? ATRM will stop using it." },
  ],
  operations: [
    { key: "pause", label: "Pause new work", description: "Block new tasks and write admissions. Already admitted work may finish; read-only inspection remains available." },
    { key: "resume", label: "Resume work", description: "Explicitly permit new admissions after reviewing the retained evidence." },
    { key: "eval", label: "Run offline checks", description: "Run nine versioned runtime contracts with scripted providers. No paid model calls.", fields: [steps] },
    { key: "prepare", label: "Prepare step limit", description: "Create a candidate bounded by the host's current step ceiling. Other permissions are unchanged.", fields: [steps] },
    { key: "evaluate", label: "Compare candidate", description: "Run the fixed baseline and proposed profile through the complete contract set.", fields: [id] },
    { key: "review", label: "Review candidate", description: "Record your decision against exact candidate and comparison IDs.", fields: [id, { key: "evaluation", label: "Comparison ID" }, { key: "decision", label: "Decision", options: ["reject", "approve"] }] },
    { key: "activate", label: "Activate profile", description: "Requires paused admissions and a passing, explicitly approved comparison.", fields: [id, { key: "review", label: "Review ID" }], confirm: "Activate this reviewed profile? Admissions must be paused first." },
    { key: "rollback", label: "Restore profile", description: "Restore the previous supported profile while paused. Choose host defaults to recover after a code upgrade.", fields: [{ key: "baseline", label: "Restore host defaults instead", type: "checkbox" }], confirm: "Restore the selected profile?" },
  ],
  recovery: [
    { key: "resolve", label: "Release interrupted call", description: "Inspect whether the effect occurred first. Releasing permits another approved attempt; it does not prove success or undo an effect.", fields: [{ key: "session", label: "Session" }, id, { key: "binding", label: "Exact binding hash" }, { key: "run", label: "Run ID", optional: true }], confirm: "Have you inspected the retained evidence and checked whether the action took effect? Releasing may allow it to run again." },
    { key: "retry-child", label: "Retry delegated job", description: "Explicitly start another attempt of a failed or interrupted read-only job. It can use paid model requests and retains its charges.", fields: [{ key: "session", label: "Session" }, id], confirm: "Start another delegated attempt using your configured model? This may incur cost." },
  ],
  grants: [
    { key: "approve", label: "Approve exact action", description: "Inspect the payload and current version below. Approval applies only to that exact action; the agent must still execute it.", fields: [id, { key: "version", label: "Exact version", type: "number" }], confirm: "Approve this exact action and version? This may authorize a Google write." },
    { key: "revoke", label: "Revoke grant", description: "Prevent a new admission. An already admitted effect may finish and is not rolled back.", fields: [id, { key: "version", label: "Exact version", type: "number" }], confirm: "Revoke this versioned grant?" },
    { key: "reconcile", label: "Check provider outcome", description: "Read provider evidence for an uncertain create. No provider write, replay or automatic sign-in.", fields: [id] },
  ],
};
const COPY: Record<Area, [string, string]> = {
  jobs: ["Your next opportunity", "A local job pipeline, with evidence behind every shortlist."],
  memory: ["A little context goes a long way", "Review, correct and manage what ATRM carries between conversations."],
  operations: ["Stay in control", "Pause admissions, inspect receipts and evaluate bounded runtime profiles."],
  recovery: ["Pick up with confidence", "Inspect interrupted work, shared budgets and delegated job receipts."],
  grants: ["You decide what happens", "Exact action payloads and versioned approvals. Uncertain outcomes stay visible."],
};

function Receipt({ value }: { value: any }) {
  if (value == null) return <span className="atrm-muted">Not recorded</span>;
  if (typeof value !== "object") return <span className="work-value">{typeof value === "boolean" ? (value ? "Yes" : "No") : String(value)}</span>;
  if (Array.isArray(value)) return value.length ? <div className="work-list">{value.map((v, i) => <div className="work-record" key={v?.id ?? i}><Receipt value={v} /></div>)}</div> : <p className="atrm-muted">Nothing recorded yet.</p>;
  return <dl className="work-receipt">{Object.entries(value).map(([key, item]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{item !== null && typeof item === "object" ? <details><summary>{Array.isArray(item) ? `${item.length} records` : "View details"}</summary><Receipt value={item} /></details> : <Receipt value={item} />}</dd></div>)}</dl>;
}

export function WorkspacePanel({ area, call, onChange, onChat }: { area: Area; call: Call; onChange: () => void; onChat?: () => void }) {
  const [target, setTarget] = useState<any>(null);
  const [data, setData] = useState<any>(null);
  const [result, setResult] = useState<any>(null);
  const [selected, setSelected] = useState<Action | null>(null);
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [query, setQuery] = useState("");
  const load = async () => {
    setError("");
    try { setData(await call(`/api/workspace/${area}`, "POST", { action: "status" })); setLoaded(true); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  useEffect(() => { let current = true; setLoaded(false); setData(null); setResult(null); setSelected(null); setError(""); setQuery("");
    call(`/api/workspace/${area}`, "POST", { action: "status" }).then(v => { if (current) { setData(v); setLoaded(true); } }).catch(e => { if (current) setError(String(e.message ?? e)); });
    return () => { current = false; };
  }, [area, call]);
  const choose = (a: Action, preset: Record<string, string | boolean> = {}, record: any = null) => {
    setTarget(record);
    setSelected(a); setResult(null); setError("");
    setValues(Object.fromEntries((a.fields ?? []).map(f => [f.key, preset[f.key] ?? (f.type === "checkbox" ? false : f.options?.[0] ?? (f.key === "max_steps" ? "20" : ""))])));
  };
  const execute = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!selected || busy || (selected.confirm && !window.confirm(selected.confirm))) return;
    const body: Record<string, unknown> = { action: selected.key };
    for (const f of selected.fields ?? []) {
      const value = values[f.key];
      if (f.optional && (value === "" || value == null)) continue;
      body[f.key] = f.type === "number" ? Number(value) : value;
    }
    if (area === "memory" && target && ["correct", "forget"].includes(selected.key)) body.expected_memory = target;
    setBusy(true); setError(""); setResult(null);
    try { const response = await call(`/api/workspace/${area}`, "POST", body); setResult(response); await load(); onChange(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  const records = area === "memory" ? data?.items : area === "grants" ? data?.actions : area === "jobs" ? data?.pipeline?.jobs : null;
  const shown = records?.filter((record: any) => JSON.stringify(record).toLowerCase().includes(query.toLowerCase()));
  return <div className="work-page" aria-busy={busy}>
    <div className="work-heading"><span className="work-eyebrow">YOUR WORKSPACE / {area}</span><h1>{COPY[area][0]}</h1><p>{COPY[area][1]}</p></div>
    {onChat && <section className="work-form"><h2>{area === "memory" ? "Tell ATRM what to keep or change" : area === "grants" ? "Prepare the exact effect in chat" : area === "operations" ? "Review runtime limits in chat" : "Ask ATRM to explain interrupted work"}</h2><p>{area === "memory" ? "Describe the preference or topic in chat. Inspect the proposed correction before approving it. Direct controls remain below." : area === "operations" ? "Ask ATRM to inspect limits, prepare a step proposal and compare it offline. Pause, resume, activation and rollback remain direct controls. While paused, use these controls; chat cannot start new tasks." : area === "grants" ? "Resolve the destination, review complete content and notifications, then approve execution. These direct controls can inspect or revoke grants separately." : "Chat can inspect local receipts and prepare a review. Release and paid retries stay behind direct controls; unknown outcomes stay unknown."}</p><button className="work-primary" onClick={onChat}>{area === "memory" ? "Review memory in chat" : area === "grants" ? "Prepare an action in chat" : area === "operations" ? "Review runtime in chat" : "Review recovery in chat"}</button></section>}
    {loaded && <div className="work-summary" role="status">
      {area === "operations" ? <><strong>{data?.operations?.compatibility === "unsupported" ? "State needs inspection" : data?.operations?.paused ? "New work is paused" : "Ready for new work"}</strong><span>{data?.operations?.effective_max_steps ?? "Unknown"} steps per task · {data?.findings?.length ?? 0} findings to inspect</span></> : area === "recovery" ? <><strong>{data?.calls?.length ?? 0} unresolved calls</strong><span>{data?.budgets?.length ?? 0} budgets · {data?.children?.length ?? 0} delegated jobs</span></> : <><strong>{records?.length ?? 0} {area === "jobs" ? "jobs in your pipeline" : area === "memory" ? "active memories" : "recorded actions"}</strong><span>{area === "jobs" ? "Your decisions stay local. No applications are sent." : area === "grants" ? "Inspect the exact payload before approving a version." : "Corrections take effect on the next model request."}</span></>}
    </div>}
    <div className="work-toolbar"><div className="work-action-menu">{ACTIONS[area].filter(a => !(area === "memory" && ["correct", "forget"].includes(a.key)) && !(area === "recovery" && ["resolve", "retry-child"].includes(a.key)) && area !== "grants" && !(area === "operations" && ["activate", "eval", "prepare", "evaluate", "review"].includes(a.key))).map(a => <button key={a.key} disabled={busy} className={`work-action ${selected?.key === a.key ? "work-action-selected" : ""}`} onClick={() => choose(a)}>{a.label}</button>)}</div><button className="atrm-button" disabled={busy} onClick={load}>Refresh</button></div>{area === "operations" && <details><summary>Advanced direct preparation controls</summary><p>Chat resolves saved references for you. These controls keep manual preparation and inspection available.</p><div className="work-action-menu">{ACTIONS.operations.filter(a => ["eval", "prepare", "evaluate", "review"].includes(a.key)).map(a => <button key={a.key} className="atrm-button" disabled={busy} onClick={() => choose(a)}>{a.label}</button>)}</div></details>}
    {error && <div className="work-error" role="alert">{error}<button className="atrm-link" onClick={load}>Try again</button></div>}
    {selected && <form className="work-form" onSubmit={execute}><div className="work-form-head"><div><h2>{selected.label}</h2><p>{selected.description}</p></div><button type="button" className="atrm-link" disabled={busy} onClick={() => setSelected(null)}>Close</button></div>
      <div>{target && <><h3>{area === "memory" ? target.text : area === "grants" ? target.operation : area === "operations" ? "Saved approved profile" : `${target.tool ?? "Delegated work"} · ${target.session}`}</h3><details><summary>Exact record & internal references</summary><Receipt value={target} /></details></>}</div>{area === "grants" && target && <><GoogleActionReview operation={target.operation} payload={target.payload} /><p>Approval here records a grant only; the agent must still execute the same action. Revocation prevents a new admission, not an already admitted effect.</p></>}{area === "operations" && target && <RuntimeReview review={target} />}<div className="work-fields">{selected.fields?.filter(f => !(target && (area === "memory" ? f.key === "id" : (area === "recovery" && ["session", "id", "binding", "run"].includes(f.key)) || (area === "grants" && ["id", "version"].includes(f.key)) || (area === "operations" && ["id", "review"].includes(f.key))))).map(f => <label key={f.key} className={f.type === "checkbox" ? "work-check" : ""}>{f.type === "checkbox" ? <><input type="checkbox" checked={values[f.key] === true} onChange={e => setValues({ ...values, [f.key]: e.target.checked })} />{f.label}</> : <><span>{f.label}{f.optional ? " (optional)" : ""}</span>{f.options ? <select value={String(values[f.key] ?? "")} onChange={e => setValues({ ...values, [f.key]: e.target.value })}>{f.options.map(o => <option key={o}>{o}</option>)}</select> : f.type === "textarea" ? <textarea required={!f.optional} value={String(values[f.key] ?? "")} onChange={e => setValues({ ...values, [f.key]: e.target.value })} /> : <input required={!f.optional} type={f.type ?? "text"} min={f.type === "number" ? 1 : undefined} step={f.type === "number" ? 1 : undefined} placeholder={f.placeholder} value={String(values[f.key] ?? "")} onChange={e => setValues({ ...values, [f.key]: e.target.value })} />}</>}</label>)}</div>
      <button className="work-primary" disabled={busy}>{busy ? "Working…" : selected.label}</button></form>}
    {result != null && <section className="work-result" aria-live="polite"><div className="work-section-head"><h2>Result</h2><button className="atrm-button" onClick={() => { const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: "application/json" })); const a = document.createElement("a"); a.href = url; a.download = `${area}-receipt.json`; a.click(); URL.revokeObjectURL(url); }}>Save receipt</button></div><Receipt value={result} /></section>}
    {!loaded && !error && <p role="status" className="work-empty">Loading your workspace…</p>}
    {loaded && area === "operations" && <section className="work-overview"><h2>Saved profile reviews</h2><p>Pause admissions before activating an approved profile. Activation and resuming are separate direct decisions. Already admitted work may finish.</p>
      {data?.reviews?.length ? data.reviews.map((record: any) => <article className="work-item" key={record.review_id ?? record.artifact_id}>{record.compatible ? <><RuntimeReview review={record} /><p>{record.approved ? "Approved review" : "Rejected review"}</p><button className="atrm-button" disabled={busy || !record.approved || !record.eligible_for_review} onClick={() => choose(ACTIONS.operations.find(a => a.key === "activate")!, {id: record.candidate_id, review: record.review_id}, record)}>Review activation</button></> : <p>Incompatible review: {record.reason}</p>}</article>) : <p>No saved reviews. Prepare, compare and review a proposal in chat first.</p>}
      {data?.truncated && Object.values(data.truncated).some(Boolean) && <p>Saved inventory is truncated; no missing profile is selected automatically.</p>}
    </section>}
    {loaded && <section className="work-overview"><div className="work-section-head"><h2>{area === "jobs" ? "Your pipeline" : area === "memory" ? "Active memories" : area === "grants" ? "Recorded actions" : "Current state"}</h2><span className="work-tag">Local to this machine</span></div>
      {records && records.length > 0 && <input className="work-filter" aria-label={`Search ${area}`} placeholder={`Search ${area === "jobs" ? "jobs, companies or stages" : area === "memory" ? "memories" : "actions"}…`} value={query} onChange={e => setQuery(e.target.value)} />}
      {records ? records.length ? <><div className="work-grid">{shown.map((record: any) => <article className="work-item" key={record.id}><span className="work-tag">{record.kind ?? record.stage ?? record.state}</span><h3>{record.text || record.titles?.join(" · ") || record.operation || "Untitled job"}</h3>{area === "memory" && <p>Origin: {record.origin} · Generation {record.generation}{record.origin === "observed" ? " · External observation, not an active user instruction" : ""}</p>}{area === "grants" && <GoogleActionReview operation={record.operation} payload={record.payload} />}{record.companies && <p>{record.companies.join(" · ")}</p>}<div className="work-item-actions">{(area === "memory" ? ["correct", "forget"] : area === "jobs" ? ["mark"] : ["approve", "revoke", "reconcile"]).map(key => <button className="atrm-link" disabled={busy || (area === "grants" && key !== "reconcile" && !record.grant)} key={key} onClick={() => choose(ACTIONS[area].find(a => a.key === key)!, { id: record.id, text: record.text ?? "", version: String(record.grant?.version ?? "") }, record)}>{ACTIONS[area].find(a => a.key === key)!.label}</button>)}</div><details><summary>Details & provenance</summary><Receipt value={record} /></details></article>)}</div>{shown.length === 0 && <p className="work-empty">No matching records. Try another search.</p>}</> : <div className="work-empty"><span className="work-empty-mark">◇</span><h3>{area === "jobs" ? "Your pipeline starts here" : area === "memory" ? "A clean slate" : "No actions recorded"}</h3><p>{area === "jobs" ? "Set your profile, then import jobs or preview a source collection plan." : area === "memory" ? "Save a preference or fact you want ATRM to remember." : "Prepared Google actions and their approval versions will appear here."}</p></div> : area === "recovery" ? <><h3>Unresolved effects</h3>{data?.calls?.length ? data.calls.map((record: any, index: number) => <article className="work-item" key={index}><h3>{record.tool} · {record.session}</h3><p>Outcome unknown. Check the retained payload and provider state before releasing.</p>{record.payload_status === "unavailable" && <p>Original arguments are unavailable in the saved transcript. The binding hash alone cannot tell you what happened.</p>}<details><summary>Payload and retained evidence</summary><Receipt value={record} /></details><button className="atrm-button" disabled={busy} onClick={() => choose(ACTIONS.recovery.find(a => a.key === "resolve")!, {session: record.session, id: record.call_id, binding: record.binding, run: record.run}, record)}>Inspect release</button></article>) : <p>No unresolved calls recorded. This is local evidence, not a live provider check.</p>}<h3>Delegated work</h3>{data?.children?.map((record: any) => <article className="work-item" key={record.job_id}><h3>{record.brief}</h3><p>{record.state} · Attempt {record.attempt} of {record.max_attempts}</p><details><summary>Receipt and shared allowance</summary><Receipt value={record} /></details>{["failed", "interrupted"].includes(record.state) && <button className="atrm-button" disabled={busy} onClick={() => choose(ACTIONS.recovery.find(a => a.key === "retry-child")!, {session: record.session, id: record.job_id}, record)}>Review retry (may use paid model calls)</button>}</article>)}<details><summary>Shared budgets & all recovery evidence</summary><Receipt value={data} /></details></> : <Receipt value={data} />}
      {area === "jobs" && <details><summary>Career profile & source history</summary><Receipt value={{ profile: data?.profile, sources: data?.pipeline?.source_history }} /></details>}
    </section>}
  </div>;
}
