// How ATRM reaches a model, chosen in the page: a coding agent the user is already signed in to on
// this machine (Claude Code, Codex), or a provider API with a key. A key typed here is sent once to
// the server on this machine, which keeps it in the private .env file; it is never shown again.
import { useEffect, useState } from "react";

export type LocalEngine = {
  id: string; name: string; installed: boolean; signed_in: boolean; message: string;
  login: string; default_model: string; models: string[]; path?: string | null;
};

export type ModelStatus = {
  engine?: string; local_engines?: Record<string, LocalEngine>;
  provider: string; model: string; priced: boolean; prices_are_for?: string | null;
  providers: { id: string; name: string; key: string; has_key: boolean }[];
};

// Suggestions only: any model the account can use may be typed.
const KNOWN: Record<string, string[]> = {
  anthropic: ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2"],
  openai: ["gpt-6.2-astra"],
  gemini: ["gemini-4-hydrogen"],
};

function engineState(engine?: LocalEngine) {
  if (!engine) return { text: "Checking…", tone: "" };
  if (!engine.installed) return { text: "Not installed", tone: "atrm-pill-warn" };
  if (!engine.signed_in) return { text: "Not signed in", tone: "atrm-pill-warn" };
  return { text: "Signed in", tone: "atrm-pill-ok" };
}

export function Model({ status, call, onChange }: {
  status?: ModelStatus; call: (path: string, method?: string, body?: unknown) => Promise<any>; onChange: () => void;
}) {
  const [engine, setEngine] = useState(status?.engine ?? "api");
  const [provider, setProvider] = useState(status?.provider ?? "anthropic");
  const [model, setModel] = useState(status?.model ?? "");
  const [key, setKey] = useState("");
  const [working, setWorking] = useState(false);
  const [message, setMessage] = useState<{ text: string; bad: boolean } | null>(null);
  useEffect(() => {
    if (status) { setEngine(status.engine ?? "api"); setProvider(status.provider); setModel(status.model); }
  }, [status?.engine, status?.provider, status?.model]);

  if (!status) return null;
  const current = status.engine ?? "api";
  const locals = Object.values(status.local_engines ?? {});
  const entry = status.providers.find((p) => p.id === provider);
  const native = engine !== "api";
  const access = status.local_engines?.[engine];
  const changed = engine !== current || provider !== status.provider || model.trim() !== status.model || key.trim() !== "";
  const choose = (next: string) => {
    setEngine(next);
    setKey("");
    setMessage(null);
    if (next === current) setModel(status.model);
    else if (next === "api") setModel(KNOWN[provider]?.[0] ?? "");
    else setModel(status.local_engines?.[next]?.default_model ?? "");
  };
  const pick = (id: string) => {
    setProvider(id);
    setKey("");
    setMessage(null);
    setModel(id === status.provider ? status.model : (KNOWN[id]?.[0] ?? ""));
  };
  const save = async () => {
    setWorking(true);
    setMessage(null);
    try {
      await call("/api/model", "POST", { engine, provider, model: model.trim(), api_key: key.trim() || undefined });
      setKey("");
      setMessage({ text: "Saved. It applies from your next message.", bad: false });
    } catch (error) {
      setMessage({ text: error instanceof Error ? error.message : String(error), bad: true });
    }
    setWorking(false);
    onChange();
  };
  const suggestions = native ? access?.models ?? [] : KNOWN[provider] ?? [];

  return (
    <section>
      <h3>Engine & model</h3>
      <div className="atrm-engines" role="radiogroup" aria-label="How ATRM reaches a model">
        {locals.map((option) => {
          const state = engineState(option);
          return (
            <label key={option.id} className={`atrm-engine${engine === option.id ? " atrm-engine-on" : ""}`}>
              <input type="radio" name="atrm-engine" value={option.id} checked={engine === option.id}
                     onChange={() => choose(option.id)} />
              <span className="atrm-engine-text">
                <strong>{option.name}</strong>
                <span>Your {option.id === "codex" ? "ChatGPT" : "Claude"} sign-in · no API key</span>
              </span>
              <span className={`atrm-pill ${state.tone}`}>{state.text}</span>
            </label>
          );
        })}
        <label className={`atrm-engine${engine === "api" ? " atrm-engine-on" : ""}`}>
          <input type="radio" name="atrm-engine" value="api" checked={engine === "api"} onChange={() => choose("api")} />
          <span className="atrm-engine-text">
            <strong>Model API</strong>
            <span>Anthropic, OpenAI or Gemini · API key</span>
          </span>
          <span className={`atrm-pill ${entry?.has_key ? "atrm-pill-ok" : ""}`}>{entry?.has_key ? "Key saved" : "Needs a key"}</span>
        </label>
      </div>
      <div className="atrm-form atrm-form-plain">
        {native && access ? (
          <div className="atrm-muted" role="status">
            {access.message}
            {access.installed && !access.signed_in ? <> Sign in with <code>{access.login}</code>.</> : null}
            <p>ATRM's tools and approvals work the same: {access.name} only supplies the model, and every tool
              call comes back to ATRM to be checked, approved and recorded. Your plan's usage limits apply;
              there is no per-request cost or request budget.</p>
          </div>
        ) : null}
        {!native && (
          <label>
            Provider
            <select value={provider} onChange={(e) => pick(e.target.value)}>
              {status.providers.map((p) => <option key={p.id} value={p.id}>{p.name}{p.has_key ? "" : " (no key yet)"}</option>)}
            </select>
          </label>
        )}
        <label>
          Model
          <input value={model} list="atrm-models" spellCheck={false} onChange={(e) => setModel(e.target.value)} />
          <datalist id="atrm-models">{suggestions.map((name) => <option key={name} value={name} />)}</datalist>
        </label>
        {!native && (
          <label>
            {entry?.name} API key
            <input type="password" value={key} autoComplete="off" spellCheck={false}
                   placeholder={entry?.has_key ? "A key is saved. Paste another to replace it." : `Paste your ${entry?.name} key`}
                   onChange={(e) => setKey(e.target.value)} />
            <span>Kept in the private .env file on this machine, as {entry?.key}.</span>
          </label>
        )}
        <div className="atrm-buttons">
          <button className="atrm-button atrm-primary"
                  disabled={working || !changed || !model.trim() || (native ? !access?.signed_in : !entry?.has_key && !key.trim())}
                  onClick={() => void save()}>Save</button>
          {native && access && !access.signed_in ? (
            <button className="atrm-button" disabled={working} onClick={onChange}>Check again</button>
          ) : null}
        </div>
      </div>
      {!native && status.prices_are_for ? (
        <div className="atrm-muted">No cost is shown for this model: the prices in atrm.toml are those of {status.prices_are_for}.</div>
      ) : null}
      {message ? <div className={message.bad ? "atrm-warning-line" : "atrm-conn-message"}>{message.text}</div> : null}
    </section>
  );
}
