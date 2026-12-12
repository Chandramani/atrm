// Settings, as one page with tabs: how ATRM reaches a model, its limits and safeguards, a check
// of the whole setup, what this conversation's session holds, and how the page looks.
import { type ReactNode, useEffect, useState } from "react";

import { Model, type ModelStatus } from "./model";

type Call = (path: string, method?: string, body?: unknown) => Promise<any>;
export type SettingsTab = "model" | "limits" | "check" | "session" | "look";
const TABS: [SettingsTab, string][] = [["model", "Engine & model"], ["limits", "Limits & safeguards"], ["check", "Setup check"], ["session", "This session"], ["look", "Appearance"]];

export type SessionInfo = {
  session?: string; model?: string; workspace?: string;
  tools?: { name: string; asks: boolean; outside: boolean; sends: boolean }[];
  mcp?: { connected: string[]; failed: Record<string, string> };
};

export function SettingsPage({ tab, setTab, model, call, onChange, info, dark, toggleTheme }: {
  tab: SettingsTab; setTab: (tab: SettingsTab) => void; model?: ModelStatus; call: Call; onChange: () => void;
  info: SessionInfo; dark: boolean; toggleTheme: () => void;
}) {
  return (
    <div className="set-page">
      <div className="set-tabs" role="tablist" aria-label="Settings">
        {TABS.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id} className={`set-tab ${tab === id ? "set-tab-on" : ""}`} onClick={() => setTab(id)}>{label}</button>
        ))}
      </div>
      <div className="set-body" role="tabpanel">
        {tab === "model" ? <div className="set-card set-narrow"><Model status={model} call={call} onChange={onChange} /></div> : null}
        {tab === "limits" ? <RuntimeSettings call={call} onChange={onChange} engine={model?.engine} /> : null}
        {tab === "check" ? <SetupCheck call={call} /> : null}
        {tab === "session" ? <Session info={info} /> : null}
        {tab === "look" ? (
          <div className="set-card set-narrow">
            <h3>Theme</h3>
            <div className="set-choice" role="radiogroup" aria-label="Theme">
              {[["Light", false], ["Dark", true]].map(([label, value]) => (
                <button key={String(label)} role="radio" aria-checked={dark === value} className={`set-choice-item ${dark === value ? "set-choice-on" : ""}`}
                        onClick={() => { if (dark !== value) toggleTheme(); }}>{label}</button>
              ))}
            </div>
            <p className="atrm-muted">Kept in this browser.</p>
          </div>
        ) : null}
      </div>
    </div>
  );
}

function Group({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <fieldset className="set-card">
      <legend>{title}</legend>
      {note ? <p className="atrm-muted set-note">{note}</p> : null}
      <div className="set-fields">{children}</div>
    </fieldset>
  );
}

function RuntimeSettings({ call, onChange, engine = "api" }: { call: Call; onChange: () => void; engine?: string }) {
  const [value, setValue] = useState<any>(null);
  const [saved, setSaved] = useState("");
  const [budget, setBudget] = useState("{}");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const native = engine !== "api";
  const take = (data: any) => { setValue(data); setBudget(JSON.stringify(data.budget, null, 2)); setSaved(JSON.stringify([data, JSON.stringify(data.budget, null, 2)])); };
  useEffect(() => { let current = true; call("/api/runtime-settings").then(data => { if (current) take(data); }).catch(e => { if (current) setError(e.message); }); return () => { current = false; }; }, [call]);
  if (!value) return <div className="set-card"><p role="status">{error || "Loading settings…"}</p></div>;
  const changed = JSON.stringify([value, budget]) !== saved;
  const save = async (event: React.FormEvent) => {
    event.preventDefault(); if (busy) return;
    setError(""); setNotice("");
    let parsed: unknown;
    try { parsed = JSON.parse(budget); } catch { setError("The request budget is not valid JSON."); return; }
    if (!window.confirm("Save these settings? They apply to idle conversations now; a running task keeps its current settings.")) return;
    setBusy(true);
    try {
      const { waiting_sessions: _w, approval_rules: _a, settings_file: _f, ...settings } = value;
      const result = await call("/api/runtime-settings", "POST", { ...settings, budget: parsed });
      take(result); onChange();
      setNotice(result.waiting_sessions?.length ? "Saved. A conversation that is working now picks these up when it finishes." : "Saved.");
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const number = (key: string, label: string, hint: string, min: number, max: number, disabled = false) => (
    <label className="set-field">
      <span className="set-label">{label}</span>
      <input type="number" min={min} max={max} required disabled={disabled} value={value[key]} onChange={e => setValue({ ...value, [key]: Number(e.target.value) })} />
      <span className="set-hint">{hint}</span>
    </label>
  );
  const toggle = (key: string, label: string, hint: string, disabled = false) => (
    <label className={`set-switch ${disabled ? "set-off" : ""}`}>
      <input type="checkbox" disabled={disabled} checked={value[key] && !disabled} onChange={e => setValue({ ...value, [key]: e.target.checked })} />
      <span><span className="set-label">{label}</span><span className="set-hint">{hint}</span></span>
    </label>
  );
  const rules = value.approval_rules ?? {};
  const list = (items: string[]) => items?.length ? items.map(item => <code key={item}>{item}</code>) : <span className="atrm-muted">none</span>;
  return (
    <form className="set-form" onSubmit={save}>
      <Group title="Limits for one task">
        {number("max_steps", native ? "Tool calls per task" : "Steps per task", "ATRM stops and reports when a task reaches this.", 1, 100)}
        {number("max_tokens", "Longest single reply (tokens)", native ? "Used with the Model API engine only." : "The most the model may write in one reply.", 1, 200000, native)}
        {number("compact_at_tokens", "Summarise history past (tokens)", "A longer conversation is summarised; the full transcript stays on disk.", 1000, 2000000)}
        {number("offload_chars", "Keep long results aside past (characters)", "A longer tool result goes to the scratchpad instead of the prompt.", 500, 1000000)}
        {number("max_tools", "Most tools offered at once", "With more than this connected, only the best matches for the task are offered.", 1, 500)}
      </Group>
      <Group title="Memory">
        {toggle("memory", "Long-term memory", "Remember facts and ways of working between conversations.")}
        {toggle("record_episodes", "Keep a one-line record of each task", "Lets a later conversation recall that something was done.", !value.memory)}
        {number("memory_budget_tokens", "Memory placed in the prompt (tokens)", "The most remembered text sent with each request.", 0, 100000, !value.memory)}
      </Group>
      <Group title="What ATRM can do">
        {toggle("present_results", "Draw results as tables, cards and charts", "When a result reads better drawn than written.")}
        {toggle("web_research", "Web research", native ? "Needs the Model API engine: it uses the provider's own search." : "Answer questions from public web pages, with sources.", native)}
        {number("web_research_max_searches", "Searches per question", "The most web searches one research question may make.", 1, 20, native || !value.web_research)}
        {toggle("subagents", "Sub-agents", "Hand read-only parts of a task to helpers that work in parallel.")}
        {number("max_subagents", "Sub-agents per task", "The most helpers one task may start.", 1, 50, !value.subagents)}
        {number("subagent_max_steps", "Steps per sub-agent", "Each helper stops at this many steps.", 1, 100, !value.subagents)}
        <label className="set-field">
          <span className="set-label">Sub-agent model</span>
          <input type="text" maxLength={200} placeholder="Same as the main model" disabled={!value.subagents} value={value.subagent_model} onChange={e => setValue({ ...value, subagent_model: e.target.value })} />
          <span className="set-hint">A smaller model here makes helpers cheaper and quicker.</span>
        </label>
      </Group>
      <Group title="Safeguards">
        {toggle("require_local_revisions", "Check a file has not changed before editing it", "An edit is refused if the file changed since ATRM last read it.")}
        {toggle("require_action_grants", "Approve each exact Google action", "A Google write runs only after you approve that exact action under Action approvals.")}
      </Group>
      <fieldset className="set-card">
        <legend>Approval rules</legend>
        <p className="atrm-muted set-note">What may run without asking is decided in the settings file, not in this page, so nothing the page loads can loosen it.
          {value.settings_file ? <> Edit <code>{value.settings_file}</code> and restart ATRM.</> : null}</p>
        <dl className="set-rules">
          <div><dt>Run without asking</dt><dd>{list(rules.auto_approve_tools)}</dd></div>
          <div><dt>Still unasked after outside content</dt><dd>{list(rules.allow_after_untrusted)}</dd></div>
          <div><dt>Changing actions after outside content</dt><dd>{rules.max_actions_after_untrusted ? `at most ${rules.max_actions_after_untrusted} per task` : "no limit"}</dd></div>
          <div><dt>Folders treated as outside content</dt><dd>{list(rules.untrusted_paths)}</dd></div>
          <div><dt>Outside content read by a tool-less model</dt><dd>{String(rules.quarantine_outside_content)}</dd></div>
          <div><dt>Ask before sending more than</dt><dd>{rules.egress_max_chars} characters, after outside content</dd></div>
        </dl>
      </fieldset>
      <details className="set-card">
        <summary>Advanced: request budget (Model API only)</summary>
        {native ? <p className="atrm-alert">Request budgets cannot govern Claude Code or Codex. Leave this off; your plan's limits apply.</p> : null}
        <p className="atrm-muted set-note">A local spending guard shared by every model request of a task. It is not a provider billing cap. Same fields as <code>[budget]</code> in the settings file.</p>
        <textarea aria-label="Request budget configuration" rows={10} value={budget} onChange={e => setBudget(e.target.value)} spellCheck={false} />
      </details>
      <div className="set-save">
        {error ? <span className="set-bad" role="alert">{error}</span> : notice ? <span role="status" className="set-good">{notice}</span> : changed ? <span className="atrm-muted">You have unsaved changes.</span> : <span />}
        <button className="work-primary" disabled={busy || !changed}>{busy ? "Saving…" : "Save changes"}</button>
      </div>
    </form>
  );
}

type Check = { label: string; state: "ok" | "fail" | "skip"; text: string };
const CHECK_NAMES: Record<string, string> = { config: "Settings file", engine: "Engine", key: "API key", workspace: "Workspace", skills: "Skills", google: "Google", model: "Model" };

function SetupCheck({ call }: { call: Call }) {
  const [checks, setChecks] = useState<Check[] | null>(null);
  const [busy, setBusy] = useState<"" | "quick" | "live">("");
  const [error, setError] = useState("");
  const run = async (live: boolean) => {
    setBusy(live ? "live" : "quick"); setError("");
    try { setChecks((await call("/api/doctor", "POST", { live })).checks); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(""); }
  };
  useEffect(() => { void run(false); }, []);
  const problems = checks?.filter(c => c.state === "fail").length ?? 0;
  return (
    <div className="set-card">
      <div className="set-check-head">
        <div>
          <h3>{checks ? (problems ? `${problems} ${problems === 1 ? "problem" : "problems"} found` : "Everything checked is working") : "Checking the setup…"}</h3>
          <p className="atrm-muted">The same checks as <code>atrm doctor</code>: settings, sign-in or key, workspace, skills and connections.</p>
        </div>
        <div className="set-check-buttons">
          <button className="atrm-button" disabled={!!busy} onClick={() => run(false)}>{busy === "quick" ? "Checking…" : "Check again"}</button>
          <button className="atrm-button atrm-primary" disabled={!!busy} title="Makes one small call to the model" onClick={() => run(true)}>{busy === "live" ? "Asking the model…" : "Also test the model"}</button>
        </div>
      </div>
      {error ? <p className="atrm-alert" role="alert">{error}</p> : null}
      {checks ? (
        <ul className="set-checks">
          {checks.map((c, i) => (
            <li key={i} className={`set-check set-check-${c.state}`}>
              <span className="set-check-mark" aria-hidden="true">{c.state === "ok" ? "✓" : c.state === "fail" ? "!" : "–"}</span>
              <span className="set-check-name">{c.label.startsWith("mcp ") ? `Connection · ${c.label.slice(4)}` : CHECK_NAMES[c.label] ?? c.label}</span>
              <span className="set-check-text">{c.state === "skip" && c.label === "model" ? `${c.text.split(" (")[0]} · not tried yet` : c.text}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function Session({ info }: { info: SessionInfo }) {
  const tools = info.tools ?? [];
  const asks = tools.filter(t => t.asks).length;
  return (
    <>
      <div className="set-card">
        <h3>This conversation's session</h3>
        <dl className="set-rules">
          <div><dt>Session</dt><dd><code>{info.session ?? "not started"}</code></dd></div>
          <div><dt>Model</dt><dd><code>{info.model ?? ""}</code></dd></div>
          <div><dt>Workspace</dt><dd><code>{info.workspace}</code></dd></div>
          {info.mcp?.connected.length ? <div><dt>Connected servers</dt><dd>{info.mcp.connected.join(", ")}</dd></div> : null}
          {Object.entries(info.mcp?.failed ?? {}).map(([name, why]) => <div key={name}><dt>{name}</dt><dd className="set-bad">{why}</dd></div>)}
        </dl>
      </div>
      <div className="set-card">
        <h3>Tools{tools.length ? ` · ${tools.length}, ${asks} ask first` : ""}</h3>
        {tools.length ? (
          <table className="set-tools">
            <thead><tr><th>Tool</th><th>Before it runs</th><th>Notes</th></tr></thead>
            <tbody>
              {tools.map(t => (
                <tr key={t.name}>
                  <td><code>{t.name}</code></td>
                  <td>{t.asks ? <span className="atrm-chip atrm-chip-asks">asks you</span> : <span className="atrm-chip">runs</span>}</td>
                  <td className="atrm-muted">{[t.outside ? "returns outside content" : "", t.sends ? "can send data out" : ""].filter(Boolean).join(" · ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="atrm-muted">Send a message in this conversation to start its session and see its tools.</p>}
      </div>
    </>
  );
}
