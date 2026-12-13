// The Connections panel: the MCP servers ATRM can use, and a form to add one.
// Saving writes to atrm.toml on your machine; nothing here is something he can do himself.

import { useState } from "react";

export type Connection = {
  name: string; transport: "http" | "stdio"; target: string; command: string; args: string[]; auth: "none" | "token" | "oauth";
  status: "connected" | "failed" | "unknown"; reason: string; tools: string[];
  allowed_tools: string[] | null; read_only_tools: string[]; auto_approve_tools: string[]; local_only: boolean; trusted: boolean; private: boolean;
};
type Tool = { name: string; description: string };
type Draft = {
  name: string; transport: "http" | "stdio"; url: string; auth: "none" | "token" | "oauth"; token: string;
  command: string; args: string; local_only: boolean; trusted: boolean; open: boolean; read_only: string[]; restricted: boolean; allowed: string; editing: boolean;
};

const EMPTY: Draft = { name: "", transport: "http", url: "", auth: "none", token: "", command: "", args: "",
                       local_only: false, trusted: false, open: false, read_only: [], restricted: false, allowed: "", editing: false };

function settingsOf(draft: Draft) {
  const shared = { ...(draft.restricted ? { allowed_tools: draft.allowed.split("\n").map((n) => n.trim()).filter(Boolean) } : {}), read_only_tools: draft.read_only, local_only: draft.local_only, trusted: draft.trusted, private: !draft.open };
  return draft.transport === "http"
    ? { transport: "http", url: draft.url.trim(), auth: draft.auth, token: draft.token, ...shared }
    : { transport: "stdio", command: draft.command.trim(), args: draft.args.split("\n").map((a) => a.trim()).filter(Boolean), ...shared };
}

export function Connections({ connections, call, onChange }: {
  connections: Connection[];
  call: (path: string, method?: string, body?: unknown) => Promise<any>;
  onChange: () => void;
}) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [tools, setTools] = useState<Tool[] | null>(null);
  const [message, setMessage] = useState("");
  const [working, setWorking] = useState("");
  const set = (change: Partial<Draft>) => setDraft((current) => (current ? { ...current, ...change } : current));

  const run = async (label: string, action: () => Promise<void>) => {
    setWorking(label);
    setMessage("");
    try {
      await action();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    } finally {
      setWorking("");
    }
  };

  const test = () => run("Testing…", async () => {
    const result = await call("/api/connections/test", "POST", { name: draft!.name, settings: settingsOf(draft!) });
    setTools(result.ok ? result.tools : null);
    setMessage(result.ok ? `Connected: ${result.tools.length} tools.` : `Could not connect: ${result.reason}`);
  });

  const save = () => run("Saving…", async () => {
    const result = await call("/api/connections", "POST", { name: draft!.name, settings: settingsOf(draft!) });
    setDraft(null);
    setTools(null);
    setMessage(result.busy?.length ? "Saved. It applies once the task in progress finishes." : "Saved. He can use it from your next message.");
    onChange();
  });

  const remove = (name: string) => {
    if (!window.confirm(`Remove the connection ${name}?`)) return;
    void run("Removing…", async () => {
      await call(`/api/connections/${encodeURIComponent(name)}`, "DELETE");
      setMessage(`Removed ${name}.`);
      onChange();
    });
  };

  const signIn = (name: string) => run("Waiting for sign-in in your browser…", async () => {
    const result = await call(`/api/connections/${encodeURIComponent(name)}/login`, "POST");
    setMessage(result.ok ? `Signed in to ${name}: ${result.tools.length} tools.` : `Sign-in did not finish: ${result.reason}`);
    onChange();
  });

  const edit = (c: Connection) => {
    setTools(null);
    setDraft({ ...EMPTY, name: c.name, transport: c.transport, url: c.transport === "http" ? c.target : "", auth: c.auth,
               command: c.command, args: c.args.join("\n"), local_only: c.local_only, trusted: c.trusted, open: c.private === false, read_only: c.read_only_tools, restricted: c.allowed_tools != null, allowed: (c.allowed_tools ?? []).join("\n"), editing: true });
  };

  return (
    <section>
      <h3>MCP servers</h3>
      {connections.length === 0 && !draft ? <div className="atrm-muted">No MCP servers yet. Add one to give him more sources and actions.</div> : null}
      {connections.map((c) => (
        <div key={c.name} className="atrm-conn">
          <div className="atrm-conn-top">
            <span className={`atrm-dot ${c.status === "connected" ? "atrm-dot-done" : c.status === "failed" ? "atrm-dot-bad" : "atrm-dot-idle"}`} />
            <strong>{c.name}</strong>
            <span className="atrm-muted">{c.status === "connected" ? `${c.tools.length} tools` : c.status === "failed" ? "not connected" : "not checked yet"}</span>
          </div>
          <div className="atrm-muted atrm-conn-target" title={c.target}>{c.target}</div>
          {c.status === "failed" ? <div className="atrm-warning-line">{c.reason}</div> : null}
          <div className="atrm-conn-actions">
            <button className="atrm-link" onClick={() => edit(c)}>Edit</button>
            {c.auth === "oauth" && c.status !== "connected" ? <button className="atrm-link" onClick={() => void signIn(c.name)}>Sign in</button> : null}
            <button className="atrm-link atrm-link-bad" onClick={() => remove(c.name)}>Remove</button>
          </div>
        </div>
      ))}

      {draft ? (
        <div className="atrm-form">
          <label>Name<input value={draft.name} disabled={draft.editing} placeholder="for example crm" onChange={(e) => set({ name: e.target.value })} /></label>
          <label>Kind
            <select value={draft.transport} onChange={(e) => { setTools(null); set({ transport: e.target.value as Draft["transport"] }); }}>
              <option value="http">A remote server, by address</option>
              <option value="stdio">A program on this machine</option>
            </select>
          </label>
          {draft.transport === "http" ? (
            <>
              <label>Address<input value={draft.url} placeholder="https://example.com/mcp" onChange={(e) => set({ url: e.target.value })} /></label>
              <label>Sign-in
                <select value={draft.auth} onChange={(e) => set({ auth: e.target.value as Draft["auth"] })}>
                  <option value="none">None</option>
                  <option value="token">An access token</option>
                  <option value="oauth">Through my browser (OAuth)</option>
                </select>
              </label>
              {draft.auth === "token" ? (
                <label>Token<input type="password" value={draft.token} autoComplete="off"
                                   placeholder={draft.editing ? "leave empty to keep the saved one" : ""} onChange={(e) => set({ token: e.target.value })} />
                  <span className="atrm-muted">Kept in the private .env file on this machine, not in the settings.</span></label>
              ) : null}
              {draft.auth === "oauth" ? <div className="atrm-muted">Save it, then use Sign in. Your browser opens the server's sign-in page.</div> : null}
            </>
          ) : (
            <>
              <label>Command<input value={draft.command} placeholder="npx" onChange={(e) => set({ command: e.target.value })} /></label>
              <label>Arguments, one per line<textarea rows={3} value={draft.args} placeholder={"-y\n@modelcontextprotocol/server-filesystem\n/path/to/folder"} onChange={(e) => set({ args: e.target.value })} /></label>
              <div className="atrm-alert">A local program runs with your own permissions. Add only ones you trust.</div>
            </>
          )}
          <label className="atrm-check"><input type="checkbox" checked={draft.local_only} onChange={(e) => set({ local_only: e.target.checked })} />
            It works only on this machine and cannot send data anywhere</label>
          <label className="atrm-check"><input type="checkbox" checked={draft.trusted} onChange={(e) => set({ trusted: e.target.checked })} />
            What it returns is my own data, not content from outside</label>
          <label className="atrm-check"><input type="checkbox" checked={draft.open} onChange={(e) => set({ open: e.target.checked })} />
            What it returns is public information, such as documentation or a public catalogue</label>

          <label className="atrm-check"><input type="checkbox" checked={draft.restricted} onChange={(e) => { setTools(null); set({ restricted: e.target.checked }); }} />
            Restrict which tools ATRM can use</label>
          {draft.restricted ? (
            <label>Allowed tool names, one per line<textarea rows={4} value={draft.allowed}
              onChange={(e) => { setTools(null); set({ allowed: e.target.value }); }} placeholder={"search_jobs\nget_job_details"} />
              <span className="atrm-muted">Use exact server tool names, without the connection prefix. Empty means no tools. No wildcard matching.</span>
            </label>
          ) : null}

          {tools ? (
            <div className="atrm-tools-pick">
              <div className="atrm-muted">Tick the tools that only read. They run without asking; the rest ask first.</div>
              {tools.map((tool) => (
                <label key={tool.name} className="atrm-check" title={tool.description}>
                  <input type="checkbox" checked={draft.read_only.includes(tool.name)}
                         onChange={(e) => set({ read_only: e.target.checked ? [...draft.read_only, tool.name] : draft.read_only.filter((n) => n !== tool.name) })} />
                  <code>{tool.name}</code> <span className="atrm-muted">{tool.description.slice(0, 70)}</span>
                </label>
              ))}
            </div>
          ) : null}

          <div className="atrm-buttons">
            <button className="atrm-button" disabled={!!working} onClick={() => void test()}>Test</button>
            <button className="atrm-button atrm-primary" disabled={!!working} onClick={() => void save()}>Save</button>
            <button className="atrm-button" disabled={!!working} onClick={() => { setDraft(null); setTools(null); setMessage(""); }}>Cancel</button>
          </div>
        </div>
      ) : (
        <button className="atrm-button atrm-add" onClick={() => { setDraft(EMPTY); setTools(null); setMessage(""); }}>Add a connection</button>
      )}
      {working ? <div className="atrm-muted">{working}</div> : null}
      {message ? <div className="atrm-conn-message">{message}</div> : null}
    </section>
  );
}


export function ConnectionGuideEntry({ onChat }: { onChat: () => void }) {
  return <section className="work-form"><h2>Ask what access your task needs</h2><p>ATRM can explain configured capabilities and minimum relevant permissions. It will not test connections, sign in or change access for you.</p><button className="work-primary" onClick={onChat}>Discuss connection needs in chat</button></section>;
}
