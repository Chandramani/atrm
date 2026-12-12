import { useEffect, useState } from "react";

type Call = (path: string, method?: string, body?: unknown) => Promise<any>;
export function RuntimeSettings({ call, onChange, engine = "api" }: { call: Call; onChange: () => void; engine?: string }) {
  const [value, setValue] = useState<any>(null);
  const [budget, setBudget] = useState("{}");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { let current = true; call("/api/runtime-settings").then(data => { if (current) { setValue(data); setBudget(JSON.stringify(data.budget, null, 2)); } }).catch(e => { if (current) setError(e.message); }); return () => { current = false; }; }, [call]);
  const save = async (event: React.FormEvent) => {
    event.preventDefault(); if (busy) return;
    setError(""); setNotice("");
    if (!window.confirm("Save these runtime settings? Changes apply to idle sessions; a running task keeps its current settings. Approval controls and spending limits may change.")) return;
    setBusy(true);
    try {
      const { waiting_sessions: _, ...settings } = value;
      const result = await call("/api/runtime-settings", "POST", { ...settings, budget: JSON.parse(budget) });
      setValue(result); onChange();
      setNotice(result.waiting_sessions.length ? "Saved. Running sessions must finish and be reopened to use these settings." : "Settings saved and idle sessions refreshed.");
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  if (!value) return <section><h3>Runtime settings</h3><p role="status">{error || "Loading settings…"}</p></section>;
  return <section><h3>Runtime & safeguards</h3><form className="runtime-form" onSubmit={save}>
    <label>{engine === "api" ? "Steps per task" : "ATRM tool calls per task"}<input type="number" min="1" max="100" required value={value.max_steps} onChange={e => setValue({ ...value, max_steps: Number(e.target.value) })} /></label>
    <label>Output tokens per response (API engine)<input disabled={engine !== "api"} type="number" min="1" max="200000" required value={value.max_tokens} onChange={e => setValue({ ...value, max_tokens: Number(e.target.value) })} /></label>
    {[["memory", "Enable long-term memory"], ["present_results", "Allow generated result views"], ["require_local_revisions", "Require observed revisions before local edits"], ["require_action_grants", "Require exact versioned Google action grants"]].map(([key, text]) => <label className="runtime-check" key={key}><input type="checkbox" checked={value[key]} onChange={e => setValue({ ...value, [key]: e.target.checked })} />{text}</label>)}
    <details><summary>Advanced: request budgets & model rates (API only)</summary>{engine !== "api" && <p className="atrm-warning-line">API request caps cannot govern the native engine’s internal requests. Keep this budget disabled; the installed tool’s subscription limits apply. Native turns have a 15-minute timeout.</p>}<p className="atrm-muted">A local spending guard shared by model requests. Missing rates refuse budgeted requests; this is not a provider billing cap. Use the same JSON fields as the budget configuration.</p><textarea aria-label="Request budget configuration" rows={12} value={budget} onChange={e => setBudget(e.target.value)} spellCheck={false} /></details>
    {error && <p className="atrm-alert" role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    <button className="work-primary" disabled={busy}>{busy ? "Saving…" : "Save runtime settings"}</button>
  </form></section>;
}
