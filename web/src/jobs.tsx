import { useEffect, useState } from "react";
import { WorkspacePanel } from "./workspace";

type Call = (path: string, method?: string, body?: unknown) => Promise<any>;
const steps = ["Profile", "Sources", "Collection", "Shortlist", "Decisions"];
const split = (value: string) => value.split(",").map(v => v.trim()).filter(Boolean);
const emptyProfile = { target_titles: [], required: {}, evidence: [] };
function CsvInput({ value, onChange, required, placeholder }: { value: string[]; onChange: (value: string[]) => void; required?: boolean; placeholder?: string }) {
  const [text, setText] = useState(value.join(", "));
  return <input required={required} value={text} placeholder={placeholder} onChange={e => { setText(e.target.value); onChange(split(e.target.value)); }} />;
}
function Link({ url }: { url: string }) {
  try { if (!["https:", "http:"].includes(new URL(url).protocol)) return null; } catch { return null; }
  return <a href={url} target="_blank" rel="noopener noreferrer">Open source ↗</a>;
}
export function JobsPanel({ call, onChange, onChat }: { call: Call; onChange: () => void; onChat?: () => void }) {
  const [advanced, setAdvanced] = useState(false);
  const [step, setStep] = useState(0), [data, setData] = useState<any>(null);
  const [profile, setProfile] = useState<any>(emptyProfile), [accepted, setAccepted] = useState(false);
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [himalayas, setHimalayas] = useState(true), [gmail, setGmail] = useState(false);
  const [labelOptions, setLabelOptions] = useState<{id: string; name: string}[]>([]);
  const [keyword, setKeyword] = useState(""), [country, setCountry] = useState(""), [labels, setLabels] = useState("");
  const [requests, setRequests] = useState(6), [records, setRecords] = useState(20);
  const [run, setRun] = useState(""), [preview, setPreview] = useState<any>(null), [collection, setCollection] = useState<any>(null);
  const [report, setReport] = useState<any>(null), [filter, setFilter] = useState("");
  const [decisions, setDecisions] = useState<Record<string, { stage: string; reason: string }>>({});
  const api = (body: any) => call("/api/workspace/jobs", "POST", body);
  const refresh = async () => { const next = await api({ action: "status" }); setData(next); return next; };
  useEffect(() => { let active = true; api({ action: "status" }).then(next => {
    if (active) { setData(next); setProfile(next.profile?.profile ?? emptyProfile); }
  }).catch(e => { if (active) setError(e.message); }); return () => { active = false; }; }, [call]);
  const perform = async (work: () => Promise<void>) => {
    if (busy) return; setBusy(true); setError(""); setNotice("");
    try { await work(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const invalidate = () => setPreview(null);
  const sourcePlan = () => ({ version: 1, sources: [
    ...(himalayas ? [{ id: "himalayas", adapter: "himalayas", query: { keyword, ...(country.trim() ? { country } : {}), sort: "recent" } }] : []),
    ...(gmail ? [{ id: "gmail-alerts", adapter: "gmail", query: { label_ids: split(labels) } }] : [])
  ], limits: { requests, pages: 3, records, wait_seconds: 90, request_timeout: 15 } });
  const updateRequired = (key: string, value: unknown) => { setAccepted(false); setProfile({ ...profile, required: { ...profile.required, [key]: value } }); };
  const loadShortlist = async () => { setReport(await api({ action: "shortlist" })); };
  const saveDecision = (id: string) => perform(async () => {
    const value = decisions[id]; if (!value?.reason.trim()) throw new Error("Add a reason before saving your decision.");
    await api({ action: "mark", id, ...value }); await refresh(); if (report) await loadShortlist();
    setNotice("Decision saved locally. No application or message was sent."); onChange();
  });
  const decisionForm = (job: any) => {
    const value = decisions[job.id] ?? { stage: job.stage, reason: job.reason ?? "" };
    return <div className="job-decision"><label>Stage<select aria-label="Stage" value={value.stage} onChange={e => setDecisions({ ...decisions, [job.id]: { ...value, stage: e.target.value } })}>{(data?.stages ?? []).map((s: string) => <option key={s}>{s}</option>)}</select></label>
      <label>Reason<textarea value={value.reason} onChange={e => setDecisions({ ...decisions, [job.id]: { ...value, reason: e.target.value } })} placeholder="What makes this worth pursuing or rejecting?" /></label>
      <button className="atrm-button" disabled={busy || !decisions[job.id]?.reason.trim()} onClick={() => saveDecision(job.id)}>Save decision</button></div>;
  };
  return <div className="work-page jobs-flow" aria-busy={busy}>
    <header className="work-heading"><span className="work-eyebrow">YOUR WORKSPACE / JOB SEARCH</span><h1>Find your next opportunity</h1><p>Ask in chat to find roles, review its plan, then inspect the evidence here.</p></header>
    {onChat && <section className="work-form"><h2>Let ATRM run the search</h2><p>Tell it the roles and locations you want. It will ask for missing preferences, propose a bounded plan, and return candidates for review. Connections and approved read-only access stay under your control.</p><button className="work-primary" onClick={onChat}>Start job search in chat</button><p>For example: “Find search engineering roles open to candidates in India. Use Himalayas and my job-alert label. Do not apply or contact anyone.”</p></section>}
    <p className="job-boundary">These inspection controls make no model calls. Chat uses your configured model. Collection is read-only and starts only after you approve a preview. Decisions stay on this machine.</p>
    <nav className="job-steps" aria-label="Job search steps">{steps.map((name, i) => <button key={name} aria-current={step === i ? "step" : undefined} onClick={() => setStep(i)} disabled={busy}><span>{i + 1}</span>{name}</button>)}</nav>
    {error && <div className="work-error" role="alert">{error}</div>}
    {notice && <p className="job-notice" role="status">{notice}</p>}
    {!data && !error && <p role="status">Loading your local workspace…</p>}
    {data && step === 0 && <form className="work-form" onSubmit={e => { e.preventDefault(); void perform(async () => {
      const result = await api({ action: "save-profile", profile, accepted }); await refresh(); setAccepted(false);
      setNotice(`Profile saved. Revision ${result.revision.slice(0, 8)}. Your career evidence is not sent to job sources.`); onChange(); setStep(1);
    }); }}><h2>Start with what matters to you</h2><p>Edit and accept your profile explicitly. Search results and rejections never change it for you.</p>
      <div className="work-fields"><label>Target roles, separated by commas<CsvInput required value={profile.target_titles} onChange={value => { setAccepted(false); setProfile({ ...profile, target_titles: value }); }} placeholder="Staff Engineer, Engineering Manager" /></label>
      {[["countries", "Eligible countries"], ["work_arrangements", "Work arrangements"], ["seniority", "Seniority"]].map(([key, label]) => <label key={key}>{label} (comma-separated)<CsvInput value={profile.required[key] ?? []} onChange={value => updateRequired(key, value)} /></label>)}
      <label>Minimum annual salary (optional)<input type="number" min="0" value={profile.required.salary_min ?? ""} onChange={e => {
        const required = { ...profile.required }; if (e.target.value === "") { delete required.salary_min; delete required.currency; } else required.salary_min = Number(e.target.value);
        setProfile({ ...profile, required }); setAccepted(false);
      }} /></label>{profile.required.salary_min != null && <label>Salary currency<input required value={profile.required.currency ?? ""} onChange={e => updateRequired("currency", e.target.value)} placeholder="INR" /></label>}</div>
      <h3>Evidence from your experience</h3><p>Use accurate examples. Matching terms must appear in their evidence text; this is literal matching, not a semantic fit score.</p>
      {profile.evidence.map((item: any, i: number) => <fieldset key={`${profile.evidence.length}-${i}`} className="job-evidence"><legend>Evidence {i + 1}</legend>{[["text", "What you did"], ["terms", "Matching terms (comma-separated)"]].map(([key, label]) => <label key={key}>{label}{key === "terms" ? <CsvInput required value={item.terms} onChange={value => { setAccepted(false); setProfile({ ...profile, evidence: profile.evidence.map((row: any, index: number) => index === i ? { ...row, terms: value } : row) }); }} /> : <input required value={item[key]} onChange={e => { setAccepted(false); setProfile({ ...profile, evidence: profile.evidence.map((row: any, index: number) => index === i ? { ...row, [key]: e.target.value } : row) }); }} />}</label>)}<button type="button" className="atrm-link" onClick={() => { setAccepted(false); setProfile({ ...profile, evidence: profile.evidence.filter((_: any, j: number) => i !== j) }); }}>Remove evidence {i + 1}</button></fieldset>)}
      <button type="button" className="atrm-button" onClick={() => { setAccepted(false); setProfile({ ...profile, evidence: [...profile.evidence, { id: `experience-${crypto.randomUUID().slice(0, 8)}`, text: "", terms: [] }] }); }}>Add experience</button>
      <label className="work-check"><input type="checkbox" checked={accepted} onChange={e => setAccepted(e.target.checked)} />I accept this profile and its constraints.</label><button className="work-primary" disabled={busy || !accepted}>Save profile & choose sources</button>
    </form>}
    {data && step === 1 && <section className="work-form"><h2>Choose where to look</h2><p>Queries go to providers. Your career evidence stays local.</p>
      <label className="work-check"><input type="checkbox" checked={himalayas} onChange={e => { setHimalayas(e.target.checked); invalidate(); }} />Himalayas · public API</label>
      {himalayas && <div className="work-fields"><label>Search keyword<input value={keyword} onChange={e => { setKeyword(e.target.value); invalidate(); }} placeholder="Python" /></label><label>Country (optional)<input value={country} onChange={e => { setCountry(e.target.value); invalidate(); }} placeholder="India" /></label></div>}
      <label className="work-check"><input type="checkbox" checked={gmail} onChange={e => { setGmail(e.target.checked); invalidate(); }} />Gmail · selected job alerts</label>
      {gmail && <><p>{data.source_settings.gmail_configured ? "Google is configured. Saved Gmail access is checked only when collection starts." : "Connect Google through Connections before collecting Gmail. There is no automatic sign-in."}</p><button className="atrm-button" disabled={busy} onClick={() => perform(async () => { const result = await api({ action: "gmail-labels" }); setLabelOptions(result.labels); setNotice("Labels loaded with one read-only request. No emails were opened."); })}>Load Gmail labels (read-only)</button>{!!labelOptions.length && <label>Dedicated job-alert label<select aria-label="Dedicated job-alert label" value={labels} onChange={e => { setLabels(e.target.value); invalidate(); }}><option value="">Select a label</option>{labelOptions.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}</select></label>}<details><summary>Enter label IDs manually</summary><label>Dedicated Gmail label IDs (comma-separated)<input value={labels} onChange={e => { setLabels(e.target.value); invalidate(); }} placeholder="Label_123 (not the display name)" /></label></details><p>Configured mailbox query: {data.source_settings.gmail_query || "None; the selected labels still restrict collection."}</p><p>Configured Google services: {data.source_settings.google_services.join(", ") || "Default services"}. This flow only reads Gmail. Alert links may lack titles and descriptions.</p></>}
      <p>LinkedIn browser discovery is not connected by this flow. Use the existing import controls for authored or saved snapshots.</p>
      <div className="work-fields"><label>Maximum source requests<input type="number" min="1" max="200" value={requests} onChange={e => { setRequests(Number(e.target.value)); invalidate(); }} /></label><label>Maximum job observations<input type="number" min="1" max="500" value={records} onChange={e => { setRecords(Number(e.target.value)); invalidate(); }} /></label></div>
      <p>Shared limits: 3 listing pages, 90 seconds of request allowance, 15 seconds per request. Each email read consumes a request.</p>
      <button className="work-primary" disabled={busy || !data.profile || (!gmail && !himalayas)} onClick={() => perform(async () => { const response = await api({ action: "collect-plan", plan: sourcePlan(), run: "preview" }); setPreview(response.plan); setCollection(null); setRun(`search-${crypto.randomUUID()}`); setStep(2); })}>Preview collection plan</button>{!data.profile && <p>Save your profile first.</p>}
    </section>}
    {data && step === 2 && <section className="work-form"><h2>Review before collecting</h2><button className="atrm-link" disabled={busy} onClick={() => { setPreview(null); setCollection(null); setRun(""); setStep(1); }}>Set up another search</button>{preview ? <><p>This exact plan uses read-only provider requests. It does not fetch application links or call a model.</p><pre className="job-plan">{JSON.stringify(preview, null, 2)}</pre><p>Run ID: <code>{run}</code></p>
      <button className="work-primary" disabled={busy || !!collection} onClick={() => perform(async () => { setCollection(await api({ action: "collect-plan", plan: preview, run, live: true })); await refresh(); setNotice("Collection ended. Inspect each source before interpreting the results."); })}>{busy ? "Collecting within your limits…" : "Start read-only collection"}</button></> : <p>Choose sources and preview a plan first. No source is contacted by opening this screen.</p>}
      <details><summary>Inspect or resume a saved run</summary><label>Existing run ID<input value={run} disabled={busy || !!preview} onChange={e => setRun(e.target.value)} /></label><button className="atrm-button" disabled={busy || !run} onClick={() => perform(async () => { const saved = await api({ action: "collection-status", run }); setCollection(saved); setPreview(saved.plan); })}>Load saved checkpoint</button></details>
      {collection && <div role="status"><h3>Run: {collection.status}</h3><p>{collection.requests} requests · {collection.pages} pages · {collection.records} observations</p>{Object.entries(collection.sources ?? {}).map(([name, value]: [string, any]) => <div className="job-source" key={name}><strong>{name}: {value.status}</strong><p>{value.records} observations · {value.done ? "Source processing ended" : "Coverage remains partial"}</p>{value.warnings?.map((w: string) => <p key={w}>{w.replaceAll("_", " ")}</p>)}</div>)}<p>Finished means processing ended, not that every source succeeded or every role is eligible.</p>
      {collection.status === "interrupted" && <button className="atrm-button" disabled={busy} onClick={() => perform(async () => { setCollection(await api({ action: "collect-plan", plan: preview, run, live: true, resume: true })); await refresh(); })}>Resume with remaining limits</button>}
      <button className="work-primary" disabled={busy || !data.profile} onClick={() => perform(async () => { await loadShortlist(); setStep(3); })}>Review saved shortlist</button></div>}
    </section>}
    {data && step === 3 && <section><div className="work-section-head"><h2>Your shortlist</h2><button className="atrm-button" disabled={busy || !data.profile} onClick={() => perform(loadShortlist)}>Refresh saved matches</button></div><p>Literal evidence overlap and declared constraints. No semantic fit score or current employer verification.</p>{!data.profile && <p>Save a profile to rank jobs.</p>}{!report && data.profile && <button className="work-primary" disabled={busy} onClick={() => perform(loadShortlist)}>Build from saved jobs</button>}
      {report && <><p role="status">{report.jobs.length} active candidates · Discovery: {report.discovery_status.replaceAll("_", " ")} · {report.archived_jobs} archived · {report.expired_jobs} expired</p><label>Filter by title, employer or assessment<input type="search" value={filter} onChange={e => setFilter(e.target.value)} /></label>{!report.jobs.length && <div className="work-empty"><h3>No active candidates yet</h3><p>Collect sources or import a saved snapshot. Rejected and closed jobs remain under Decisions.</p></div>}{report.jobs.filter((j: any) => [...j.titles, ...j.companies, j.verdict].join(" ").toLowerCase().includes(filter.toLowerCase())).map((job: any) => <article className="job-card" key={job.id}><span className={`job-verdict job-${job.verdict}`}>{job.verdict.replaceAll("_", " ")}</span><h3>{job.titles.join(" / ") || "Title not supplied"}</h3><p>{job.companies.join(" / ") || "Employer not supplied"} · {job.stage}</p><details><summary>Why this assessment?</summary><ul>{job.constraints.map((c: any) => <li key={c.constraint}>{c.constraint.replaceAll("_", " ")}: <strong>{c.state}</strong></li>)}</ul><p>Missing: {job.unknown_fields.join(", ") || "No core fields"}. Conflicting: {job.conflicting_fields.join(", ") || "None recorded"}.</p>{job.evidence_matches.map((m: any, i: number) => <blockquote key={i}><strong>{m.term}</strong><p>Your evidence: {m.career_evidence}</p><p>Posting excerpt: {m.job_excerpt}</p></blockquote>)}{!job.evidence_matches.length && <p>No literal career-evidence matches. Fit remains unestablished.</p>}{job.sources.map((s: any, i: number) => <div className="job-source" key={i}><Link url={s.url} /><p>{s.source} · Retrieved {s.retrieved_at}</p>{s.attribution && <p>Source: {s.attribution.name}</p>}</div>)}</details>{decisionForm(job)}</article>)}</>}
    </section>}
    {data && step === 4 && <section><h2>Your saved decisions</h2><p>“Applied” records an application you made elsewhere. Nothing is submitted here.</p>{!data.pipeline.jobs.length && <div className="work-empty"><h3>Your pipeline starts here</h3><p>Collect or import jobs, then save a decision from the shortlist.</p></div>}{data.pipeline.jobs.map((job: any) => <article className="job-card" key={job.id}><h3>{job.titles.join(" / ") || "Title not supplied"}</h3><p>{job.companies.join(" / ") || "Employer not supplied"} · {job.stage}</p><p>{job.reason || "No decision recorded yet."}</p>{decisionForm(job)}</article>)}</section>}
    <details onToggle={e => setAdvanced(e.currentTarget.open)}><summary>Advanced file imports, exports and receipts</summary>{advanced && <WorkspacePanel area="jobs" call={call} onChange={() => { void refresh(); onChange(); }} />}</details>
  </div>;
}
