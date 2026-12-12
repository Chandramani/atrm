import { HttpAgent } from "@ag-ui/client";
import {
  CopilotChat,
  CopilotKit,
  useAgent,
  useCopilotKit,
  useDefaultRenderTool,
  useInterrupt,
} from "@copilotkit/react-core/v2";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { Approval, Session, ToolCard, ToolNotes } from "./cards";
import { type Connection, Connections } from "./connections";
import { Google, type GoogleStatus } from "./google";
import { type ModelStatus } from "./model";
import { type Skill, Skills } from "./skills";
import { Activity } from "./activity";
import { ContextPreview } from "./context";
import { SettingsPage, type SettingsTab } from "./settings";
import { WorkspacePanel } from "./workspace";
import { applyTheme } from "./theme";

const AGENT = "atrm";
const SERVER = import.meta.env.DEV ? (import.meta.env.VITE_ATRM_URL ?? "http://127.0.0.1:8765") : "";
// The server writes its token into the page it serves. Nothing else is given it.
const TOKEN = import.meta.env.DEV
  ? (import.meta.env.VITE_ATRM_TOKEN ?? "")
  : (document.querySelector('meta[name="atrm-token"]')?.getAttribute("content") ?? "");

// When a chat opens, CopilotKit asks the agent for that thread's history. The plain HTTP agent
// cannot answer; this one asks the server, which replays the saved conversation.
class AtrmAgent extends HttpAgent {
  connect(input: Parameters<HttpAgent["run"]>[0]) {
    return new HttpAgent({ url: `${this.url}/connect`, headers: this.headers }).run(input);
  }

  clone() {
    return Object.setPrototypeOf(super.clone(), AtrmAgent.prototype) as this;
  }

  // The stop button. Closing the page's connection is not enough: the server is told to stop
  // the work itself, the model call and any tool or sub-agent in progress.
  abortRun() {
    if (this.threadId) {
      void fetch(`${SERVER}/api/conversations/${encodeURIComponent(this.threadId)}/stop`, { method: "POST", headers: { "x-atrm-token": TOKEN } })
        .catch(() => {});
    }
    super.abortRun();
    // Said in the chat, so it is clear the silence that follows is on purpose.
    this.addMessage({ id: crypto.randomUUID(), role: "assistant", content: "*Stopped. Steps already finished are kept.*" });
  }
}

const agent = new AtrmAgent({ url: `${SERVER}/agent`, headers: { "x-atrm-token": TOKEN } });

// The conversation the page is showing is remembered, so a reload returns to it.
const THREAD_KEY = "atrm-thread";
function rememberedThread(): string {
  try {
    const saved = (window.localStorage.getItem(THREAD_KEY) ?? window.localStorage.getItem("son-of-anton-thread"));
    if (saved) return saved;
  } catch { /* storage may be unavailable; a fresh conversation is fine */ }
  return crypto.randomUUID();
}

export default function App() {
  const [threadId, setThreadId] = useState(rememberedThread);
  // The skill he follows for what is asked next. It travels with each request to the server.
  const [skill, setSkill] = useState<string | null>(null);
  useEffect(() => {
    try { window.localStorage.setItem(THREAD_KEY, threadId); } catch { /* not essential */ }
  }, [threadId]);
  return (
    <CopilotKit agents__unsafe_dev_only={{ [AGENT]: agent }} properties={skill ? { skill } : {}}>
      <Workspace threadId={threadId} openThread={setThreadId} skill={skill} setSkill={setSkill} />
    </CopilotKit>
  );
}

type Conversation = { thread: string; title: string; pinned: boolean; updated: number; messages: number; outside_content: boolean };

type Info = {
  model?: string; workspace?: string; session?: string; google?: string[];
  skills?: { name: string; description: string }[];
  tools?: { name: string; asks: boolean; outside: boolean; sends: boolean }[];
  memory?: { id: string; kind: string; text: string }[];
  attention?: { unresolved_calls: number; paused: boolean };
  mcp?: { connected: string[]; failed: Record<string, string> };
  connections?: Connection[];
  google_status?: GoogleStatus;
};

// One way to talk to the server: every request carries the token the page was given.
async function call(path: string, method = "GET", body?: unknown) {
  const reply = await fetch(`${SERVER}${path}`, {
    method, headers: { "x-atrm-token": TOKEN, ...(body ? { "content-type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(data.error ?? `The server answered ${reply.status}.`);
  return data;
}

type View = "jobs" | "operations" | "recovery" | "grants" | "skills" | "memory" | "connections" | "activity" | "settings";

// Small line drawings, so the page needs no icon package.
const PATHS: Record<string, ReactNode> = {
  plus: <path d="M12 5v14M5 12h14" />,
  search: <><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></>,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  pin: <path d="M9 4h6l-1 6 3 3H7l3-3zM12 13v7" />,
  pencil: <path d="M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  spark: <path d="M12 3l1.9 5.6L19.5 10.5 13.9 12.4 12 18l-1.9-5.6L4.5 10.5l5.6-1.9zM19 16l.7 2.1 2.1.7-2.1.7L19 21.6l-.7-2.1-2.1-.7 2.1-.7z" />,
  memory: <><path d="M12 5a3 3 0 0 0-5.8 1A3.5 3.5 0 0 0 4 12a3.5 3.5 0 0 0 3 5.5 3 3 0 0 0 5 1.5z" /><path d="M12 5a3 3 0 0 1 5.8 1A3.5 3.5 0 0 1 20 12a3.5 3.5 0 0 1-3 5.5 3 3 0 0 1-5 1.5" /></>,
  plug: <path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4" />,
  activity: <path d="M3 12h4l3-8 4 16 3-8h4" />,
  settings: <><circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1" /></>,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4" /></>,
  moon: <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />,
  brief: <><rect x="4" y="5" width="16" height="15" rx="2" /><path d="M8 3v4M16 3v4M4 10h16" /></>,
  file: <><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5M9 13h6M9 17h6" /></>,
  globe: <><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" /></>,
  dots: <><circle cx="5" cy="12" r="1.4" /><circle cx="12" cy="12" r="1.4" /><circle cx="19" cy="12" r="1.4" /></>,
  chevron: <path d="m9 6 6 6-6 6" />,
  shield: <path d="M12 3 5 6v5c0 4.5 3 8.3 7 10 4-1.7 7-5.5 7-10V6z" />,
  life: <><circle cx="12" cy="12" r="9" /><circle cx="12" cy="12" r="3.5" /><path d="m5.6 5.6 3.9 3.9M14.5 14.5l3.9 3.9M18.4 5.6l-3.9 3.9M9.5 14.5l-3.9 3.9" /></>,
  sliders: <path d="M4 7h9M17 7h3M4 17h3M11 17h9M15 4.5v5M9 14.5v5" />,
  calendar: <><rect x="4" y="5" width="16" height="15" rx="2" /><path d="M8 3v4M16 3v4M4 10h16M9 15l2 2 4-4" /></>,
};
function Icon({ name, size = 16 }: { name: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{PATHS[name]}</svg>
  );
}

// What an empty conversation offers. Each starts a real task he can do out of the box.
type Starter = { label: string; icon: string; tone: string; text: string };
const STARTERS: Starter[] = [
  { label: "Brief", icon: "brief", tone: "blue", text: "Prepare today's brief from my notes and what is due this week." },
  { label: "Documents", icon: "file", tone: "green", text: "List the documents in my workspace and say in a line what each one is." },
  { label: "Web", icon: "globe", tone: "amber", text: "Research what is new in AI agent memory this year and give me the key points with sources." },
  { label: "Memory", icon: "memory", tone: "violet", text: "What do you remember about me and how I like things done?" },
];
const CALENDAR: Starter = { label: "Calendar", icon: "calendar", tone: "violet", text: "What do I have coming up this week, and what should I prepare for?" };

// On a narrow screen the sidebar lies over the conversation, so it starts closed and closes after a choice.
const narrow = () => window.matchMedia("(max-width: 720px)").matches;

const THEME_KEY = "atrm-theme";
function useTheme(): [boolean, () => void] {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  const toggle = () => {
    const next = !dark;
    applyTheme(next);
    try { window.localStorage.setItem(THEME_KEY, next ? "dark" : "light"); } catch { /* not essential */ }
    setDark(next);
  };
  return [dark, toggle];
}

function Workspace({ threadId, openThread, skill, setSkill }: {
  threadId: string; openThread: (id: string) => void; skill: string | null; setSkill: (name: string | null) => void;
}) {
  // Every tool call is drawn as a card that fits what the tool does.
  useDefaultRenderTool({ render: (props: any) => <ToolCard {...props} /> }, []);

  // An action that needs a yes or no arrives as an interrupt, and the answer resumes the task.
  useInterrupt({
    agentId: AGENT,
    render: ({ interrupt, resolve }: any) => <Approval interrupt={interrupt} onAnswer={(payload) => resolve(payload)} />,
  });

  const { agent: live } = useAgent({ agentId: AGENT });
  const { copilotkit } = useCopilotKit();
  const state = (live.state ?? {}) as any;
  // A starter card, or a follow-up chosen in a drawn interface, is sent as an ordinary message.
  const ask = (text: string) => {
    live.addMessage({ id: crypto.randomUUID(), role: "user", content: text });
    void copilotkit.runAgent({ agent: live });
  };
  const [info, setInfo] = useState<Info>({});
  const [infoError, setInfoError] = useState("");
  const [view, setView] = useState<View | null>(null);
  const [sidebar, setSidebar] = useState(() => !narrow());
  const [refresh, setRefresh] = useState(0);
  const [conversations, setConversations] = useState<Conversation[] | null>(null);
  const [skills, setSkills] = useState<Skill[]>([]);
  const [model, setModel] = useState<ModelStatus | undefined>();
  const [dark, toggleTheme] = useTheme();
  const thread = encodeURIComponent(threadId);
  const scopedCall = useCallback((path: string, method?: string, body?: unknown) => call(path + (path.includes("?") ? "&" : "?") + `thread=${thread}`, method, body), [thread]);
  const featureView = view && PAGES.includes(view);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("model");
  const [preview, setPreview] = useState(false);
  const [more, setMore] = useState(false);
  const [toast, setToast] = useState("");
  const [epoch, setEpoch] = useState(0);  // bumped to load the conversation again from the server
  useEffect(() => { if (!toast) return; const t = window.setTimeout(() => setToast(""), 6000); return () => window.clearTimeout(t); }, [toast]);
  const openSettings = (tab: SettingsTab) => { setSettingsTab(tab); setView("settings"); };
  // Replace this conversation's history with a summary of it. The full transcript stays on disk.
  const summarise = async () => {
    const result = await call(`/api/conversations/${thread}/compact`, "POST", {});
    setEpoch((n) => n + 1); setRefresh((n) => n + 1);
    return `Summarised: ${result.before} messages are now ${result.after}. The full transcript is kept on this machine.`;
  };
  const stamp = JSON.stringify([state.usage, state.outside_content, Object.keys(state.tools ?? {}).length, live.messages.length > 0]);

  useEffect(() => {
    let cancelled = false;
    call(`/api/info?thread=${thread}`)
      .then((data) => { if (!cancelled) { setInfo(data); setInfoError(""); } })
      .catch((error) => { if (!cancelled) setInfoError(error.message ?? "Could not load workspace information."); });
    call("/api/conversations")
      .then((data) => { if (!cancelled) setConversations(data.conversations ?? []); })
      .catch(() => { if (!cancelled) setConversations((known) => known ?? []); });
    call("/api/skills")
      .then((data) => { if (!cancelled) setSkills(data.skills ?? []); })
      .catch(() => {});
    call("/api/model")
      .then((data) => { if (!cancelled) setModel(data); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [stamp, thread, refresh]);

  const forget = (id: string) => {
    if (!window.confirm("Delete this conversation? Its transcript will be removed from this machine.")) return;
    call(`/api/conversations/${encodeURIComponent(id)}`, "DELETE")
      .then(() => { if (id === threadId) openThread(crypto.randomUUID()); setRefresh((n) => n + 1); })
      .catch((error) => window.alert(error instanceof Error ? error.message : String(error)));
  };

  // A new name for a conversation, or a pin that keeps it at the top of the list.
  const relabel = (id: string, change: { title?: string; pinned?: boolean }) => {
    call(`/api/conversations/${encodeURIComponent(id)}`, "PATCH", change)
      .then(() => setRefresh((n) => n + 1))
      .catch((error) => window.alert(error instanceof Error ? error.message : String(error)));
  };

  const saved = conversations?.find((c) => c.thread === threadId);
  // The greeting is for a conversation that has not started; a saved one is about to load its history.
  const fresh = conversations !== null && !saved && live.messages.length === 0 && !live.isRunning;
  const google = info.google_status?.state === "connected";
  const starters = google && info.google_status?.services.includes("calendar") ? [...STARTERS.slice(0, 3), CALENDAR] : STARTERS;
  const usage = state.usage ?? {};
  // The + button beside the message box, and "/" typed in it: pick a skill, or see what is connected.
  const google_label = google ? `Google · ${info.google_status?.services.join(", ")}` : "Google · not connected";
  const menu = [
    { label: skill ? `Skill · ${skill}` : "Use a skill", items: [
      ...skills.map((s) => ({ label: `${s.name === skill ? "✓ " : ""}${s.name}`, action: () => setSkill(s.name === skill ? null : s.name) })),
      "-" as const,
      ...(skill ? [{ label: "Stop using a skill", action: () => setSkill(null) }] : []),
      { label: "New skill, or change one…", action: () => setView("skills") },
    ] },
    { label: "Connections", items: [
      { label: google_label, action: () => setView("connections") },
      ...(info.connections ?? []).map((c) => ({
        label: `${c.name} · ${c.status === "connected" ? `${c.tools.length} tools` : c.status === "failed" ? "not connected" : "not checked yet"}`,
        action: () => setView("connections"),
      })),
      "-" as const,
      { label: "Add a connection…", action: () => setView("connections") },
    ] },
  ];
  return (
    <ToolNotes.Provider value={state.tools ?? {}}>
    <Session.Provider value={{ outside: state.outside_content ?? null, ask }}>
    <SkillInUse.Provider value={{ skill, stop: () => setSkill(null) }}>
    <div className={`atrm-app ${sidebar ? "" : "atrm-app-wide"}`}>
      <Sidebar conversations={conversations ?? []} current={threadId} forget={forget} relabel={relabel} hide={() => setSidebar(false)}
               open={(id) => { openThread(id); if (narrow()) setSidebar(false); }}
               attention={info.attention} view={view} show={(next) => { setView(view === next ? null : next); if (narrow()) setSidebar(false); }} />
      <div className="atrm-centre">
        <header className="atrm-header">
          <div className="atrm-header-left">
            <button className="atrm-icon-button" title={sidebar ? "Hide the sidebar" : "Show the sidebar"}
                    aria-label={sidebar ? "Hide the sidebar" : "Show the sidebar"} onClick={() => setSidebar(!sidebar)}>
              <Icon name="menu" />
            </button>
            <div className="atrm-title" title={saved?.title}>{saved?.title ?? "New chat"}</div>
          </div>
          <div className="atrm-status">
            {state.outside_content ? (
              <span className="atrm-pill atrm-pill-warn" title="Allowlisted actions now ask before they run.">
                Outside content read · {String(state.outside_content).split(",")[0]}
              </span>
            ) : (
              info.attention?.paused
                ? <button className="atrm-pill atrm-pill-warn atrm-pill-button" title="New tasks and changing actions are refused until work is resumed" onClick={() => setView("operations")}>New work is paused</button>
                : <span className="atrm-pill atrm-pill-ok">Ready to help</span>
            )}
            {usage.steps ? (
              <span className="atrm-pill">
                {usage.steps} {state.engine && state.engine !== "api" ? "tool call" : "step"}{usage.steps === 1 ? "" : "s"} · {usage.usage_complete === false ? "usage incomplete" : `${Number(usage.input_tokens).toLocaleString()} in · ${Number(usage.output_tokens).toLocaleString()} out`}
                {usage.cost != null ? ` · est. $${Number(usage.cost).toFixed(3)}` : state.engine && state.engine !== "api" ? " · subscription usage" : " · cost unavailable"}
              </span>
            ) : null}
            {skill ? (
              <span className="atrm-pill atrm-pill-skill" title="He follows this skill for what you ask next.">
                Skill · {skill}
                <button aria-label={`Stop using the skill ${skill}`} title="Stop using it" onClick={() => setSkill(null)}><Icon name="close" size={11} /></button>
              </span>
            ) : null}
            <button className="atrm-pill atrm-pill-button" title="Change the engine or the model" onClick={() => openSettings("model")}>
              {model?.engine && model.engine !== "api" ? `${model.local_engines?.[model.engine]?.name ?? model.engine} · ` : ""}{model?.model ?? state.model ?? info.model ?? ""}
            </button>
            <button className="atrm-icon-button" title={dark ? "Switch to light" : "Switch to dark"} aria-label={dark ? "Switch to light" : "Switch to dark"} onClick={toggleTheme}>
              <Icon name={dark ? "sun" : "moon"} />
            </button>
            <div className="atrm-more">
              <button className="atrm-icon-button" title="More for this conversation" aria-label="More for this conversation" aria-haspopup="menu" aria-expanded={more} onClick={() => setMore(!more)}>
                <Icon name="dots" />
              </button>
              {more ? (
                <>
                  <div className="atrm-more-veil" onClick={() => setMore(false)} />
                  <div className="atrm-more-menu" role="menu">
                    <button role="menuitem" onClick={() => { setMore(false); setPreview(true); }}>What is sent to the model…</button>
                    <button role="menuitem" disabled={!saved || live.isRunning} title={!saved ? "Nothing to summarise yet" : undefined}
                            onClick={() => { setMore(false); if (window.confirm("Summarise this conversation to save space? ATRM continues from the summary. The full transcript stays on this machine.")) summarise().then(setToast).catch((e) => setToast(e instanceof Error ? e.message : String(e))); }}>
                      Summarise this conversation
                    </button>
                    <button role="menuitem" onClick={() => { setMore(false); openSettings("check"); }}>Check the setup</button>
                    <button role="menuitem" onClick={() => { setMore(false); openSettings("session"); }}>Session and tools</button>
                  </div>
                </>
              ) : null}
            </div>
          </div>
        </header>
        {infoError && <div className="work-error" role="alert">{infoError}<button className="atrm-link" onClick={() => setRefresh(n => n + 1)}>Reconnect</button></div>}
        <div className={`atrm-main ${featureView ? "atrm-main-workspace" : ""}`}>
          <main className={`atrm-chat ${fresh ? "atrm-chat-fresh" : ""}`}>
            <CopilotChat key={`${threadId}-${epoch}`} agentId={AGENT} threadId={threadId}
                         labels={{ chatInputPlaceholder: skill ? `Ask ATRM, following ${skill}…` : "Ask ATRM anything…",
                                   chatInputToolbarAddButtonLabel: "Skills and connections" }}
                         input={{ toolsMenu: menu, disclaimer: BelowTheBox }} />
            {fresh ? <Hero starters={starters} ask={ask} connect={info.google_status && !google ? () => setView("connections") : undefined} /> : null}
          </main>
          {view ? (
            <Drawer view={view} close={() => setView(null)} info={info} session={state.session}
                    dark={dark} toggleTheme={toggleTheme} skills={skills} skill={skill} setSkill={setSkill} model={model}
                    call={scopedCall} tab={settingsTab} setTab={setSettingsTab} stamp={stamp}
                    onChange={() => setRefresh((n) => n + 1)} />
          ) : null}
        </div>
      </div>
      {preview ? <ContextPreview call={scopedCall} skill={skill} close={() => setPreview(false)} summarise={summarise} /> : null}
      {toast ? <div className="atrm-toast" role="status" onClick={() => setToast("")}>{toast}</div> : null}
    </div>
    </SkillInUse.Provider>
    </Session.Provider>
    </ToolNotes.Provider>
  );
}

// The line under the message box. While a skill is on it says so, right where the next message is typed.
const SkillInUse = createContext<{ skill: string | null; stop: () => void }>({ skill: null, stop: () => {} });
function BelowTheBox() {
  const { skill, stop } = useContext(SkillInUse);
  if (!skill) return <div className="atrm-below">Local workspace · You stay in control of actions.</div>;
  return (
    <div className="atrm-below">
      <span className="atrm-below-skill"><Icon name="spark" size={13} />Following the skill <strong>{skill}</strong> for what you ask next</span>
      <button className="atrm-link" onClick={stop}>Stop using it</button>
    </div>
  );
}

function Hero({ starters, ask, connect }: { starters: Starter[]; ask: (text: string) => void; connect?: () => void }) {
  return (
    <div className="atrm-hero">
      <div className="atrm-hero-inner">
        <div className="atrm-hero-mark"><Icon name="spark" size={26} /></div>
        <h1>Make room for your best work.</h1>
        <p>Your notes, opportunities and next steps. One calm place to move things forward.</p>
        <div className="atrm-starters">
          {starters.map((s) => (
            <button key={s.label} className="atrm-starter" onClick={() => ask(s.text)}>
              <span className={`atrm-starter-label atrm-tone-${s.tone}`}><Icon name={s.icon} size={14} />{s.label}</span>
              <span className="atrm-starter-text">{s.text}</span>
            </button>
          ))}
        </div>
        {connect ? (
          <button className="atrm-hero-connect" onClick={connect}>
            <Icon name="plug" size={14} />Connect Google to ask about your mail, calendar and documents
          </button>
        ) : null}
      </div>
    </div>
  );
}

const DAY = 24 * 60 * 60;
function grouped(conversations: Conversation[]): [string, Conversation[]][] {
  const midnight = new Date().setHours(0, 0, 0, 0) / 1000;
  const groups: [string, Conversation[]][] = [["Pinned", []], ["Today", []], ["Last 7 days", []], ["Last 30 days", []], ["Older", []]];
  for (const c of conversations) {
    const slot = c.pinned ? 0 : c.updated >= midnight ? 1 : c.updated >= midnight - 7 * DAY ? 2 : c.updated >= midnight - 30 * DAY ? 3 : 4;
    groups[slot][1].push(c);
  }
  return groups.filter(([, items]) => items.length > 0);
}

const GROUPS_KEY = "atrm-nav-closed";
function Sidebar({ conversations, current, open, forget, relabel, hide, view, show, attention }: {
  attention?: { unresolved_calls: number; paused: boolean };
  conversations: Conversation[]; current: string; open: (id: string) => void; forget: (id: string) => void; hide: () => void;
  relabel: (id: string, change: { title?: string; pinned?: boolean }) => void;
  view: View | null; show: (view: View) => void;
}) {
  const [query, setQuery] = useState("");
  const [renaming, setRenaming] = useState<{ thread: string; title: string } | null>(null);
  const rename = () => {
    if (renaming) relabel(renaming.thread, { title: renaming.title.trim() });
    setRenaming(null);
  };
  const groups = useMemo(() => {
    const wanted = query.trim().toLowerCase();
    return grouped(wanted ? conversations.filter((c) => c.title.toLowerCase().includes(wanted)) : conversations);
  }, [conversations, query]);
  // What he works with, and how you keep watch over what he does. Each group folds away.
  const groups_nav: [string, [View, string, string][]][] = [
    ["Assistant", [["skills", "spark", "Skills"], ["memory", "memory", "Memory"], ["connections", "plug", "Connections"], ["jobs", "brief", "Job search"]]],
    ["Oversight", [["activity", "activity", "Activity"], ["grants", "shield", "Action approvals"], ["recovery", "life", "Recovery & budgets"], ["operations", "sliders", "Runtime controls"]]],
  ];
  const [closed, setClosed] = useState<string[]>(() => {
    try { return JSON.parse(window.localStorage.getItem(GROUPS_KEY) ?? "[]"); } catch { return []; }
  });
  const fold = (name: string) => {
    const next = closed.includes(name) ? closed.filter((n) => n !== name) : [...closed, name];
    setClosed(next);
    try { window.localStorage.setItem(GROUPS_KEY, JSON.stringify(next)); } catch { /* not essential */ }
  };
  const badge = (id: View) => id === "recovery" && attention?.unresolved_calls ? String(attention.unresolved_calls)
    : id === "operations" && attention?.paused ? "paused" : "";
  return (
    <aside className="atrm-sidebar">
      <div className="atrm-brand" title="Assistant to the Regional Manager">
        <span className="atrm-brand-mark"><Icon name="spark" size={15} /></span>ATRM
        <button className="atrm-icon-button atrm-sidebar-close" title="Hide the sidebar" aria-label="Hide the sidebar" onClick={hide}><Icon name="close" /></button>
      </div>
      <button className="atrm-new" onClick={() => open(crypto.randomUUID())}><Icon name="plus" />New chat</button>
      <label className="atrm-search">
        <Icon name="search" size={14} />
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search conversations" aria-label="Search conversations" />
      </label>
      <nav className="atrm-threads">
        {groups.map(([name, items]) => (
          <div key={name}>
            <div className="atrm-group-name">{name}</div>
            {items.map((c) => (
              <div key={c.thread} className={`atrm-thread ${c.thread === current ? "atrm-thread-current" : ""}`}>
                {renaming?.thread === c.thread ? (
                  <input className="atrm-thread-rename" autoFocus onFocus={(e) => e.target.select()} value={renaming.title} aria-label="Conversation name" maxLength={120}
                         onChange={(e) => setRenaming({ thread: c.thread, title: e.target.value })} onBlur={rename}
                         onKeyDown={(e) => { if (e.key === "Enter") rename(); else if (e.key === "Escape") setRenaming(null); }} />
                ) : (
                  <>
                    <button className="atrm-thread-open" onClick={() => open(c.thread)} onDoubleClick={() => setRenaming({ thread: c.thread, title: c.title })}
                            title={`${c.title}\n${new Date(c.updated * 1000).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} · ${c.messages} ${c.messages === 1 ? "message" : "messages"}${c.outside_content ? " · read outside content" : ""}`}>
                      {c.title}
                    </button>
                    <span className="atrm-thread-actions">
                      <button className={c.pinned ? "atrm-thread-pinned" : ""} title={c.pinned ? "Unpin" : "Pin to the top"}
                              aria-label={`${c.pinned ? "Unpin" : "Pin"} the conversation ${c.title}`}
                              onClick={() => relabel(c.thread, { pinned: !c.pinned })}><Icon name="pin" size={13} /></button>
                      <button title="Rename" aria-label={`Rename the conversation ${c.title}`}
                              onClick={() => setRenaming({ thread: c.thread, title: c.title })}><Icon name="pencil" size={13} /></button>
                      <button className="atrm-thread-forget" title="Delete this conversation" aria-label={`Delete the conversation ${c.title}`}
                              onClick={() => forget(c.thread)}><Icon name="close" size={13} /></button>
                    </span>
                  </>
                )}
              </div>
            ))}
          </div>
        ))}
        {groups.length === 0 ? (
          <div className="atrm-muted atrm-threads-empty">{query.trim() ? "No conversation matches that." : "Your conversations will be listed here."}</div>
        ) : null}
      </nav>
      <div className="atrm-sidebar-foot">
        {groups_nav.map(([name, links]) => {
          const open_ = !closed.includes(name);
          const flagged = links.some(([id]) => badge(id));
          return (
            <div key={name} className="atrm-nav-group">
              <button className="atrm-nav-head" aria-expanded={open_} onClick={() => fold(name)}>
                <span className={`atrm-nav-chevron ${open_ ? "atrm-nav-open" : ""}`}><Icon name="chevron" size={12} /></span>{name}
                {!open_ && flagged ? <span className="atrm-nav-flag" aria-label="needs attention" /> : null}
              </button>
              {open_ ? links.map(([id, icon, label]) => (
                <button key={id} className={`atrm-foot-link ${view === id ? "atrm-foot-current" : ""}`} aria-current={view === id ? "page" : undefined} onClick={() => show(id)}>
                  <Icon name={icon} />{label}
                  {badge(id) ? <span className="atrm-nav-badge">{badge(id)}</span> : null}
                </button>
              )) : null}
            </div>
          );
        })}
        <button className={`atrm-foot-link atrm-foot-settings ${view === "settings" ? "atrm-foot-current" : ""}`} aria-current={view === "settings" ? "page" : undefined} onClick={() => show("settings")}>
          <Icon name="settings" />Settings
        </button>
      </div>
    </aside>
  );
}

const PAGES: View[] = ["jobs", "memory", "operations", "recovery", "grants", "settings"];
const TITLES: Record<View, string> = { jobs: "Job search", operations: "Runtime controls", recovery: "Recovery & budgets", grants: "Action approvals", skills: "Skills", memory: "Memory", connections: "Connections", activity: "Activity", settings: "Settings" };

function Drawer({ view, close, info, session, call, onChange, dark, toggleTheme, skills, skill, setSkill, model, tab, setTab, stamp }: {
  tab: SettingsTab; setTab: (tab: SettingsTab) => void; stamp: unknown;
  view: View; close: () => void; info: Info; session?: string; dark: boolean; toggleTheme: () => void;
  skills: Skill[]; skill: string | null; setSkill: (name: string | null) => void; model?: ModelStatus;
  call: (path: string, method?: string, body?: unknown) => Promise<any>; onChange: () => void;
}) {
  return (
    <aside className={`atrm-panel ${PAGES.includes(view) ? "atrm-panel-workspace" : ""}`}>
      <div className="atrm-panel-head">
        <h2>{TITLES[view]}</h2>
        <button className={PAGES.includes(view) ? "atrm-button" : "atrm-icon-button"} title="Back to the conversation" aria-label="Close" onClick={close}>
          {PAGES.includes(view) ? "Back to chat" : <Icon name="close" />}
        </button>
      </div>
      {view === "skills" ? <Skills skills={skills} using={skill} use={setSkill} call={call} onChange={onChange} /> : null}
      {["jobs", "memory", "operations", "recovery", "grants"].includes(view) ? <WorkspacePanel key={view} area={view as "jobs" | "memory" | "operations" | "recovery" | "grants"} call={call} onChange={onChange} /> : null}
      {view === "connections" ? (
        <>
          <Google status={info.google_status} call={call} onChange={onChange} />
          <Connections connections={info.connections ?? []} call={call} onChange={onChange} />
        </>
      ) : null}
      {view === "activity" ? <Activity call={call} stamp={stamp} /> : null}
      {view === "settings" ? (
        <SettingsPage tab={tab} setTab={setTab} model={model} call={call} onChange={onChange} dark={dark} toggleTheme={toggleTheme}
                      info={{ session: session ?? info.session, model: info.model, workspace: info.workspace, tools: info.tools, mcp: info.mcp }} />
      ) : null}
    </aside>
  );
}
