import { HttpAgent } from "@ag-ui/client";
import {
  CopilotChat,
  CopilotKit,
  useAgent,
  useConfigureSuggestions,
  useCopilotKit,
  useDefaultRenderTool,
  useInterrupt,
} from "@copilotkit/react-core/v2";
import { useEffect, useState } from "react";

import { Approval, Session, ToolCard, ToolNotes } from "./cards";
import { type Connection, Connections } from "./connections";

const AGENT = "son-of-anton";
const SERVER = import.meta.env.DEV ? (import.meta.env.VITE_SOA_URL ?? "http://127.0.0.1:8765") : "";
// The server writes its token into the page it serves. Nothing else is given it.
const TOKEN = import.meta.env.DEV
  ? (import.meta.env.VITE_SOA_TOKEN ?? "")
  : (document.querySelector('meta[name="soa-token"]')?.getAttribute("content") ?? "");

// When a chat opens, CopilotKit asks the agent for that thread's history. The plain HTTP agent
// cannot answer; this one asks the server, which replays the saved conversation.
class SoaAgent extends HttpAgent {
  connect(input: Parameters<HttpAgent["run"]>[0]) {
    return new HttpAgent({ url: `${this.url}/connect`, headers: this.headers }).run(input);
  }

  clone() {
    return Object.setPrototypeOf(super.clone(), SoaAgent.prototype) as this;
  }
}

const agent = new SoaAgent({ url: `${SERVER}/agent`, headers: { "x-soa-token": TOKEN } });

// The conversation the page is showing is remembered, so a reload returns to it.
const THREAD_KEY = "son-of-anton-thread";
function rememberedThread(): string {
  try {
    const saved = window.localStorage.getItem(THREAD_KEY);
    if (saved) return saved;
  } catch { /* storage may be unavailable; a fresh conversation is fine */ }
  return crypto.randomUUID();
}

export default function App() {
  const [threadId, setThreadId] = useState(rememberedThread);
  useEffect(() => {
    try { window.localStorage.setItem(THREAD_KEY, threadId); } catch { /* not essential */ }
  }, [threadId]);
  return (
    <CopilotKit agents__unsafe_dev_only={{ [AGENT]: agent }}>
      <Workspace threadId={threadId} openThread={setThreadId} />
    </CopilotKit>
  );
}

type Conversation = { thread: string; title: string; updated: number; messages: number; outside_content: boolean };

type Info = {
  model?: string; workspace?: string; session?: string; google?: string[];
  skills?: { name: string; description: string }[];
  tools?: { name: string; asks: boolean; outside: boolean; sends: boolean }[];
  memory?: { id: string; kind: string; text: string }[];
  actions?: { time: string; session: string; tool: string; decision: string; after_outside_content: string | null; warnings: string[] }[];
  mcp?: { connected: string[]; failed: Record<string, string> };
  connections?: Connection[];
};

// One way to talk to the server: every request carries the token the page was given.
async function call(path: string, method = "GET", body?: unknown) {
  const reply = await fetch(`${SERVER}${path}`, {
    method, headers: { "x-soa-token": TOKEN, ...(body ? { "content-type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(data.error ?? `The server answered ${reply.status}.`);
  return data;
}

function Workspace({ threadId, openThread }: { threadId: string; openThread: (id: string) => void }) {
  // Every tool call is drawn as a card that fits what the tool does.
  useDefaultRenderTool({ render: (props: any) => <ToolCard {...props} /> }, []);

  // An action that needs a yes or no arrives as an interrupt, and the answer resumes the task.
  useInterrupt({
    agentId: AGENT,
    render: ({ interrupt, resolve }: any) => <Approval interrupt={interrupt} onAnswer={(payload) => resolve(payload)} />,
  });

  useConfigureSuggestions({
    suggestions: [
      { title: "What's coming up?", message: "What do I have coming up this week?" },
      { title: "Today's brief", message: "Prepare today's brief." },
      { title: "Weekly review", message: "Review this week and propose next week's priorities." },
      { title: "What do you know about me?", message: "What do you remember about me and how I like things done?" },
    ],
    available: "always",
  });

  const { agent: live } = useAgent({ agentId: AGENT });
  const { copilotkit } = useCopilotKit();
  const state = (live.state ?? {}) as any;
  // A follow-up chosen in a drawn interface is sent as an ordinary message from the user.
  const ask = (text: string) => {
    live.addMessage({ id: crypto.randomUUID(), role: "user", content: text });
    void copilotkit.runAgent({ agent: live });
  };
  const [info, setInfo] = useState<Info>({});
  const [panel, setPanel] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const thread = encodeURIComponent(threadId);
  const stamp = JSON.stringify([state.usage, state.outside_content, Object.keys(state.tools ?? {}).length]);

  useEffect(() => {
    let cancelled = false;
    call(`/api/info?thread=${thread}`)
      .then((data) => { if (!cancelled) setInfo(data); })
      .catch(() => {});
    call("/api/conversations")
      .then((data) => { if (!cancelled) setConversations(data.conversations ?? []); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [stamp, thread, refresh]);

  const forget = (id: string) => {
    if (!window.confirm("Delete this conversation? Its transcript will be removed from this machine.")) return;
    call(`/api/conversations/${encodeURIComponent(id)}`, "DELETE")
      .then(() => { if (id === threadId) openThread(crypto.randomUUID()); setRefresh((n) => n + 1); })
      .catch((error) => window.alert(error instanceof Error ? error.message : String(error)));
  };

  const usage = state.usage ?? {};
  return (
    <ToolNotes.Provider value={state.tools ?? {}}>
    <Session.Provider value={{ outside: state.outside_content ?? null, ask }}>
    <div className="soa-app">
      <header className="soa-header">
        <div className="soa-brand">Son of Anton</div>
        <div className="soa-status">
          {state.outside_content ? (
            <span className="soa-pill soa-pill-warn" title="Allowlisted actions now ask before they run.">
              Outside content read · {String(state.outside_content).split(",")[0]}
            </span>
          ) : (
            <span className="soa-pill soa-pill-ok">Only your own data so far</span>
          )}
          {usage.steps ? (
            <span className="soa-pill">
              {usage.steps} steps · {Number(usage.input_tokens).toLocaleString()} in · {Number(usage.output_tokens).toLocaleString()} out
              {usage.cost != null ? ` · $${Number(usage.cost).toFixed(3)}` : ""}
            </span>
          ) : null}
          <span className="soa-pill">{state.model ?? info.model ?? ""}</span>
          <button className="soa-button" onClick={() => setPanel(!panel)}>{panel ? "Hide panel" : "Show panel"}</button>
        </div>
      </header>
      <div className="soa-main">
        <main className="soa-chat">
          <CopilotChat key={threadId} agentId={AGENT} threadId={threadId}
                       labels={{ chatInputPlaceholder: "Ask Son of Anton to do something…" }} />
        </main>
        {panel ? (
          <Panel info={info} session={state.session} conversations={conversations} current={threadId}
                 open={openThread} forget={forget}
                 call={(path, method, body) => call(path + (path.includes("?") ? "&" : "?") + `thread=${thread}`, method, body)}
                 onChange={() => setRefresh((n) => n + 1)} />
        ) : null}
      </div>
    </div>
    </Session.Provider>
    </ToolNotes.Provider>
  );
}

function Panel({ info, session, call, onChange, conversations, current, open, forget }: {
  info: Info; session?: string;
  conversations: Conversation[]; current: string; open: (id: string) => void; forget: (id: string) => void;
  call: (path: string, method?: string, body?: unknown) => Promise<any>; onChange: () => void;
}) {
  return (
    <aside className="soa-panel">
      <section>
        <h3>Conversations</h3>
        <button className="soa-button soa-add" onClick={() => open(crypto.randomUUID())}>New conversation</button>
        {conversations.map((c) => (
          <div key={c.thread} className={`soa-chat-row ${c.thread === current ? "soa-chat-current" : ""}`}>
            <button className="soa-chat-open" onClick={() => open(c.thread)} title={c.title}>
              <span className="soa-chat-title">{c.title}</span>
              <span className="soa-muted">
                {new Date(c.updated * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}
                {" · "}{c.messages} {c.messages === 1 ? "message" : "messages"}{c.outside_content ? " · outside content" : ""}
              </span>
            </button>
            <button className="soa-link soa-link-bad" title="Delete this conversation" onClick={() => forget(c.thread)}>×</button>
          </div>
        ))}
        {conversations.length === 0 ? <div className="soa-muted">Your conversations will be listed here.</div> : null}
      </section>
      <section>
        <h3>Session</h3>
        <div className="soa-row"><span>Name</span><code>{session ?? info.session ?? "not started"}</code></div>
        <div className="soa-row"><span>Workspace</span><code title={info.workspace}>{info.workspace?.split("/").slice(-2).join("/")}</code></div>
        {info.google?.length ? <div className="soa-row"><span>Google, read-only</span><span>{info.google.join(", ")}</span></div> : null}
        {info.mcp?.connected.length ? <div className="soa-row"><span>MCP servers</span><span>{info.mcp.connected.join(", ")}</span></div> : null}
        {Object.entries(info.mcp?.failed ?? {}).map(([name, why]) => (
          <div key={name} className="soa-row soa-row-bad"><span>{name}</span><span>{why}</span></div>
        ))}
      </section>
      <Connections connections={info.connections ?? []} call={call} onChange={onChange} />
      <section>
        <h3>Memory</h3>
        {info.memory?.length ? info.memory.map((m) => (
          <div key={m.id} className="soa-memory"><span className="soa-chip">{m.kind}</span> {m.text}</div>
        )) : <div className="soa-muted">Nothing remembered yet. Tell him a preference and he will ask to save it.</div>}
      </section>
      <section>
        <h3>Recent actions</h3>
        {info.actions?.length ? info.actions.map((a, i) => (
          <div key={i} className={`soa-action ${a.decision.startsWith("refused") ? "soa-action-refused" : ""}`}>
            <div><code>{a.tool}</code> <span className="soa-muted">{a.decision}</span></div>
            <div className="soa-muted">{a.time}{a.after_outside_content ? " · after outside content" : ""}</div>
            {a.warnings.map((w, j) => <div key={j} className="soa-warning-line">{w}</div>)}
          </div>
        )) : <div className="soa-muted">No action has changed or sent anything yet.</div>}
      </section>
      <section>
        <h3>Tools</h3>
        <div className="soa-chips">
          {(info.tools ?? []).map((t) => (
            <span key={t.name} className={`soa-chip ${t.asks ? "soa-chip-asks" : ""}`}
                  title={[t.asks ? "asks before running" : "runs without asking", t.outside ? "returns outside content" : "", t.sends ? "can send data out" : ""].filter(Boolean).join(" · ")}>
              {t.name}{t.asks ? " ·ask" : ""}{t.sends ? " ·send" : ""}
            </span>
          ))}
        </div>
        {!info.tools ? <div className="soa-muted">Send a message to start a session.</div> : null}
      </section>
      <section>
        <h3>Skills</h3>
        {(info.skills ?? []).map((s) => <div key={s.name} className="soa-skill"><code>{s.name}</code><div className="soa-muted">{s.description}</div></div>)}
      </section>
    </aside>
  );
}
