// What would be sent to the model for the next message, without sending it: the parts of the
// system prompt, the tools offered, and how much of the conversation is carried.
import { useEffect, useState } from "react";

type Call = (path: string, method?: string, body?: unknown) => Promise<any>;
type Report = {
  sections: { status: string; tokens: number; section: string }[]; tools_offered: number; tools_total: number; tool_tokens: number;
  offered: string[]; not_offered: string[]; total_tokens: number; history_tokens: number; history_messages: number; compact_at: number;
};

export function ContextPreview({ call, skill, close, summarise }: { call: Call; skill: string | null; close: () => void; summarise: () => Promise<string> }) {
  const [task, setTask] = useState("");
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const load = async () => {
    setBusy(true); setError("");
    try { setReport(await call("/api/context", "POST", { task, skill })); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  useEffect(() => { void load(); }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close]);
  const total = report ? report.total_tokens + report.history_tokens : 0;
  const bar = (tokens: number) => ({ width: `${total ? Math.max(2, Math.round((tokens / total) * 100)) : 0}%` });
  return (
    <div className="ctx-veil" onClick={close}>
      <div className="ctx-box" role="dialog" aria-modal="true" aria-label="What is sent to the model" onClick={e => e.stopPropagation()}>
        <div className="ctx-head">
          <h2>What is sent to the model</h2>
          <button className="atrm-button" onClick={close}>Close</button>
        </div>
        <p className="atrm-muted">An estimate for your next message in this conversation{skill ? <>, following the skill <strong>{skill}</strong></> : null}. Nothing is sent to work it out.</p>
        <form className="ctx-ask" onSubmit={e => { e.preventDefault(); void load(); }}>
          <input placeholder="Type a message to see which tools it would be offered (optional)" aria-label="Message to preview" value={task} onChange={e => setTask(e.target.value)} />
          <button className="atrm-button" disabled={busy}>{busy ? "Working…" : "Preview"}</button>
        </form>
        {error ? <p className="atrm-alert" role="alert">{error}</p> : null}
        {report ? (
          <>
            <div className="ctx-total"><strong>About {total.toLocaleString()} tokens</strong><span className="atrm-muted">before your message</span></div>
            <table className="ctx-table">
              <tbody>
                {report.sections.map((row, i) => (
                  <tr key={i} className={row.status === "included" || row.status === "kept" ? "" : "ctx-dim"}>
                    <td>{row.section}{row.status !== "included" && row.status !== "kept" ? <span className="atrm-chip">{row.status}</span> : null}</td>
                    <td className="ctx-num">{row.tokens.toLocaleString()}</td>
                    <td className="ctx-bar"><span style={bar(row.tokens)} /></td>
                  </tr>
                ))}
                <tr><td>Tools · {report.tools_offered} of {report.tools_total} offered</td><td className="ctx-num">{report.tool_tokens.toLocaleString()}</td><td className="ctx-bar"><span style={bar(report.tool_tokens)} /></td></tr>
                <tr><td>Conversation so far · {report.history_messages} {report.history_messages === 1 ? "message" : "messages"}</td><td className="ctx-num" title={report.history_messages && !report.history_tokens ? "Its size is known after the next reply" : undefined}>{report.history_messages && !report.history_tokens ? "not measured yet" : report.history_tokens.toLocaleString()}</td><td className="ctx-bar"><span style={bar(report.history_tokens)} /></td></tr>
              </tbody>
            </table>
            {report.not_offered.length ? (
              <details><summary>{report.not_offered.length} tools not offered for this message</summary><div className="atrm-chips">{report.not_offered.map(t => <span key={t} className="atrm-chip">{t}</span>)}</div></details>
            ) : null}
            <details><summary>{report.offered.length} tools offered</summary><div className="atrm-chips">{report.offered.map(t => <span key={t} className="atrm-chip">{t}</span>)}</div></details>
            <div className="ctx-foot">
              <span className="atrm-muted">{note || `The conversation is summarised on its own past ${report.compact_at.toLocaleString()} tokens.`}</span>
              <button className="atrm-button" disabled={busy || report.history_messages < 4}
                      title={report.history_messages < 4 ? "This conversation is too short to need a summary" : "Replace the history with a summary; the full transcript stays on disk"}
                      onClick={async () => { setBusy(true); setError(""); try { setNote(await summarise()); await load(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); } }}>
                Summarise the conversation now
              </button>
            </div>
          </>
        ) : !error ? <p role="status" className="atrm-muted">Working it out…</p> : null}
      </div>
    </div>
  );
}
