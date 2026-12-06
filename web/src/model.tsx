// Which provider and model he runs on, chosen in the page. A key typed here is sent once to the
// server on this machine, which keeps it in the private .env file; it is never shown again.
import { useEffect, useState } from "react";

export type ModelStatus = {
  provider: string; model: string; priced: boolean; prices_are_for?: string | null;
  providers: { id: string; name: string; key: string; has_key: boolean }[];
};

// Suggestions only: any model the account can use may be typed.
const KNOWN: Record<string, string[]> = {
  anthropic: ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5", "claude-fable-5-2"],
  openai: ["gpt-6.2-astra"],
  gemini: ["gemini-4-hydrogen"],
};

export function Model({ status, call, onChange }: {
  status?: ModelStatus; call: (path: string, method?: string, body?: unknown) => Promise<any>; onChange: () => void;
}) {
  const [provider, setProvider] = useState(status?.provider ?? "anthropic");
  const [model, setModel] = useState(status?.model ?? "");
  const [key, setKey] = useState("");
  const [working, setWorking] = useState(false);
  const [message, setMessage] = useState<{ text: string; bad: boolean } | null>(null);
  useEffect(() => {
    if (status) { setProvider(status.provider); setModel(status.model); }
  }, [status?.provider, status?.model]);

  if (!status) return null;
  const entry = status.providers.find((p) => p.id === provider);
  const changed = provider !== status.provider || model.trim() !== status.model || key.trim() !== "";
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
      await call("/api/model", "POST", { provider, model: model.trim(), api_key: key.trim() || undefined });
      setKey("");
      setMessage({ text: "Saved. It applies from your next message.", bad: false });
    } catch (error) {
      setMessage({ text: error instanceof Error ? error.message : String(error), bad: true });
    }
    setWorking(false);
    onChange();
  };

  return (
    <section>
      <h3>Model</h3>
      <div className="atrm-form atrm-form-plain">
        <label>
          Provider
          <select value={provider} onChange={(e) => pick(e.target.value)}>
            {status.providers.map((p) => <option key={p.id} value={p.id}>{p.name}{p.has_key ? "" : " (no key yet)"}</option>)}
          </select>
        </label>
        <label>
          Model
          <input value={model} list="atrm-models" spellCheck={false} onChange={(e) => setModel(e.target.value)} />
          <datalist id="atrm-models">{(KNOWN[provider] ?? []).map((name) => <option key={name} value={name} />)}</datalist>
        </label>
        <label>
          {entry?.name} API key
          <input type="password" value={key} autoComplete="off" spellCheck={false}
                 placeholder={entry?.has_key ? "A key is saved. Paste another to replace it." : `Paste your ${entry?.name} key`}
                 onChange={(e) => setKey(e.target.value)} />
          <span>Kept in the private .env file on this machine, as {entry?.key}.</span>
        </label>
        <div className="atrm-buttons">
          <button className="atrm-button atrm-primary" disabled={working || !changed || !model.trim() || (!entry?.has_key && !key.trim())}
                  onClick={() => void save()}>Save</button>
        </div>
      </div>
      {status.prices_are_for ? (
        <div className="atrm-muted">No cost is shown for this model: the prices in atrm.toml are those of {status.prices_are_for}.</div>
      ) : null}
      {message ? <div className={message.bad ? "atrm-warning-line" : "atrm-conn-message"}>{message.text}</div> : null}
    </section>
  );
}
