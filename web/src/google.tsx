// Connecting Google from the page: add the OAuth client once, sign in through the browser,
// disconnect, and explicitly opt in to approved Calendar/Drive writes.
import { useState } from "react";

export type GoogleStatus = { state: "not_set_up" | "signed_out" | "connected"; services: string[]; reason: string; write_services?: string[]; configured_writes?: string[] };

const SERVICES: [string, string][] = [["gmail", "Gmail"], ["calendar", "Calendar"], ["drive", "Drive"]];

export function Google({ status, call, onChange }: {
  status?: GoogleStatus; call: (path: string, method?: string, body?: unknown) => Promise<any>; onChange: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<{ name: string; text: string } | null>(null);
  const [writes, setWrites] = useState<string[] | null>(null);
  const selectedWrites = writes ?? status?.configured_writes ?? [];
  const [wanted, setWanted] = useState<string[]>(SERVICES.map(([id]) => id));
  const [working, setWorking] = useState("");
  const [message, setMessage] = useState("");
  const state = status?.state ?? "not_set_up";

  const attempt = async (label: string, work: () => Promise<void>) => {
    setWorking(label);
    setMessage("");
    try {
      await work();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    } finally {
      setWorking("");
      onChange();
    }
  };
  const signIn = () => attempt("Waiting for you to approve in the browser tab that just opened…", async () => {
    await call("/api/google/login", "POST");
    setOpen(false);
  });
  const save = () => attempt("Saving…", async () => {
    await call("/api/google", "POST", { credentials: file?.text ?? "", services: wanted });
    setFile(null);
  }).then(() => { if (file) void signIn(); });
  const disconnect = () => {
    if (!window.confirm("Disconnect Google? Access is revoked at Google and the saved sign-in is removed from this machine.")) return;
    void attempt("Disconnecting…", async () => { await call("/api/google", "DELETE"); });
  };

  return (
    <section>
      <h3>Google</h3>
      <div className="soa-conn-top">
        <span className={`soa-dot ${state === "connected" ? "soa-dot-done" : "soa-dot-idle"}`} />
        <strong>{state === "connected" ? "Connected" : state === "signed_out" ? "Set up, not signed in" : "Not connected"}</strong>
      </div>
      {state === "connected" ? (
        <>
          <div className="soa-chips">{status!.services.map((s) => <span key={s} className="soa-chip">{s}</span>)}</div>
          <div className="soa-muted soa-google-note">{status?.write_services?.length ? `Approved writes: ${status.write_services.join(", ")}. Gmail remains read-only.` : "Read-only access. Calendar and Drive writes can be enabled below."}</div>
          <div className="soa-conn-actions"><button className="soa-link soa-link-bad" disabled={!!working} onClick={disconnect}>Disconnect</button></div>
        </>
      ) : null}
      {state === "signed_out" ? (
        <>
          <div className="soa-muted soa-google-note">Sign in once in your browser. Google asks for the permissions you selected. Writes require another consent when enabled.</div>
          <button className="soa-button soa-primary soa-add" disabled={!!working} onClick={() => void signIn()}>Sign in with Google</button>
          <div className="soa-conn-actions"><button className="soa-link" disabled={!!working} onClick={() => setOpen(!open)}>{open ? "Cancel" : "Use a different client file"}</button></div>
        </>
      ) : null}
      {state === "not_set_up" ? (
        <>
          <div className="soa-muted soa-google-note">Let him read your Gmail, Calendar and Drive, so he can answer from them and include them in a brief.</div>
          {open ? null : <button className="soa-button soa-primary soa-add" onClick={() => setOpen(true)}>Connect Google</button>}
        </>
      ) : null}
      {state === "connected" ? <div className="soa-form">
        <strong>Allow actions</strong>
        <div className="soa-muted">Calendar: create, edit and cancel events. Drive: create files/folders and edit or trash files available to this app. Actions ask before running unless you explicitly allowlist them.</div>
        {(["calendar", "drive"] as const).filter((s) => status!.services.includes(s)).map((s) => <label key={s} className="soa-check">
          <input type="checkbox" checked={selectedWrites.includes(s)} disabled={!!working}
            onChange={(e) => setWrites(e.target.checked ? [...selectedWrites, s] : selectedWrites.filter((x) => x !== s))} />
          {s === "calendar" ? "Calendar actions" : "Drive actions (files accessible to this app)"}
        </label>)}
        <button className="soa-button" disabled={!!working} onClick={() => void attempt("Saving permissions…", async () => {
          await call("/api/google/permissions", "POST", { write_services: selectedWrites });
          await call("/api/google/login", "POST");
          setWrites(null);
        })}>Save permissions and sign in again</button>
      </div> : null}
      {open && state !== "connected" ? (
        <div className="soa-form">
          <ol className="soa-steps">
            <li>
              In <a href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noreferrer noopener">Google Cloud</a>,
              create an OAuth client of type <strong>Desktop app</strong> and download its JSON. Enable the Gmail, Calendar and Drive APIs in the same project.
            </li>
            <li>Choose that file here. It names this copy of Son of Anton to Google and stays on this machine.</li>
          </ol>
          <label>
            Client file
            <input type="file" accept="application/json,.json"
                   onChange={(e) => {
                     const chosen = e.target.files?.[0];
                     if (!chosen) return setFile(null);
                     void chosen.text().then((text) => setFile({ name: chosen.name, text: text.slice(0, 20000) }));
                   }} />
          </label>
          <div className="soa-tools-pick">
            {SERVICES.map(([id, label]) => (
              <label key={id} className="soa-check">
                <input type="checkbox" checked={wanted.includes(id)}
                       onChange={(e) => setWanted(e.target.checked ? [...wanted, id] : wanted.filter((w) => w !== id))} />
                {label}
              </label>
            ))}
          </div>
          <div className="soa-buttons">
            <button className="soa-button soa-primary" disabled={!file || !wanted.length || !!working} onClick={() => void save()}>Save and sign in</button>
            <button className="soa-button" disabled={!!working} onClick={() => setOpen(false)}>Cancel</button>
          </div>
        </div>
      ) : null}
      {working ? <div className="soa-conn-message">{working}</div> : null}
      {message ? <div className="soa-warning-line">{message}</div> : null}
      {!message && status?.reason && state === "signed_out" ? <div className="soa-warning-line">{status.reason}</div> : null}
    </section>
  );
}
