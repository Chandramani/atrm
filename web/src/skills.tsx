// Skills: workflows he can follow. Use one in the chat, write your own, or change a built-in one,
// which makes a copy of your own that replaces it.
import { useState } from "react";

export type Skill = { name: string; description: string; instructions: string; tools: string[]; builtin: boolean; replaces_builtin: boolean };
type Draft = { name: string; description: string; instructions: string; tools: string; existing: boolean };

const EMPTY: Draft = { name: "", description: "", instructions: "", tools: "", existing: false };

export function Skills({ skills, using, use, call, onChange, onChat }: {
  skills: Skill[]; using: string | null; use: (name: string | null) => void;
  call: (path: string, method?: string, body?: unknown) => Promise<any>; onChange: () => void; onChat?: () => void;
}) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [message, setMessage] = useState("");
  const [working, setWorking] = useState(false);

  const attempt = async (work: () => Promise<void>) => {
    setWorking(true);
    setMessage("");
    try { await work(); } catch (error) { setMessage(error instanceof Error ? error.message : String(error)); }
    setWorking(false);
    onChange();
  };
  const save = () => attempt(async () => {
    if (!draft) return;
    if (!window.confirm(`Save ${draft.name} with ${draft.tools.trim() ? "these tool restrictions" : "UNRESTRICTED tool access"}? Review the steps and permissions first. This does not run the skill.`)) return;
    await call("/api/skills", "POST", {
      name: draft.name.trim(), description: draft.description, instructions: draft.instructions,
      tools: draft.tools.split(/[\s,]+/).filter(Boolean),
    });
    setDraft(null);
  });
  const remove = (skill: Skill) => {
    const ask = skill.replaces_builtin ? `Delete your version of ${skill.name}? The built-in one comes back.` : `Delete the skill ${skill.name}?`;
    if (!window.confirm(ask)) return;
    void attempt(async () => {
      await call(`/api/skills/${encodeURIComponent(skill.name)}`, "DELETE");
      if (using === skill.name && !skill.replaces_builtin) use(null);
    });
  };
  const edit = (skill: Skill) => {
    setMessage("");
    setDraft({ name: skill.name, description: skill.description, instructions: skill.instructions, tools: skill.tools.join(", "), existing: true });
  };

  return (
    <section>
      {onChat && <div className="work-form"><h2>Describe the workflow, review the skill</h2><p>ATRM can draft instructions and explain the exact tools needed. Review both before approving installation. You choose separately when to use it.</p><button className="work-primary" onClick={onChat}>Draft a skill in chat</button></div>}
      <div className="atrm-muted atrm-lead">
        A skill is a set of steps he follows for one kind of task. Press Use, then ask in the chat. He follows it until you switch it off.
      </div>
      {skills.map((skill) => (
        <div key={skill.name} className="atrm-conn">
          <div className="atrm-conn-top">
            <strong>{skill.name}</strong>
            <span className="atrm-chip">{skill.builtin ? "built in" : skill.replaces_builtin ? "your version" : "yours"}</span>
            {using === skill.name ? <span className="atrm-chip atrm-chip-asks">in use</span> : null}
          </div>
          <div className="atrm-muted">{skill.description}</div>
          {skill.tools.length ? <div className="atrm-muted">Tool patterns: {skill.tools.join(", ")}</div> : <div className="atrm-warning-line">Unrestricted: all otherwise available tools</div>}
          <div className="atrm-conn-actions">
            <button className="atrm-link" disabled={working} onClick={() => { if (using === skill.name) use(null); else void attempt(async () => { const result = await call("/api/skills/refresh", "POST", {}); if (result.waiting_sessions?.length) throw new Error("A conversation is still working. Stop or finish it before selecting the newly saved skill."); use(skill.name); }); }}>{using === skill.name ? "Stop using" : "Use"}</button>
            <button className="atrm-link" onClick={() => edit(skill)}>{skill.builtin ? "Customise" : "Edit"}</button>
            {skill.builtin ? null : <button className="atrm-link atrm-link-bad" disabled={working} onClick={() => remove(skill)}>Delete</button>}
          </div>
        </div>
      ))}
      {draft ? (
        <div className="atrm-form">
          <label>
            Name
            <input value={draft.name} disabled={draft.existing} placeholder="for example meeting-prep" maxLength={40}
                   onChange={(e) => setDraft({ ...draft, name: e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, "-") })} />
          </label>
          <label>
            What it is for
            <input value={draft.description} placeholder="Prepare for a meeting from past notes" maxLength={300}
                   onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
          </label>
          <label>
            Steps to follow
            <textarea rows={10} value={draft.instructions}
                      placeholder={"1. Search the workspace for the company and the attendees.\n2. Summarise the last three interactions.\n3. Propose three questions to ask."}
                      onChange={(e) => setDraft({ ...draft, instructions: e.target.value })} />
          </label>
          <label>
            Tools it may use (optional)
            <input value={draft.tools} placeholder="read_file, search_files, gmail_*"
                   onChange={(e) => setDraft({ ...draft, tools: e.target.value })} />
            <span>Leave empty to allow every tool. While the skill runs, nothing else can be called.</span>
          </label>
          <div className="atrm-buttons">
            <button className="atrm-button atrm-primary" disabled={working || !draft.name || !draft.description.trim() || !draft.instructions.trim()}
                    onClick={() => void save()}>Save</button>
            <button className="atrm-button" onClick={() => { setDraft(null); setMessage(""); }}>Cancel</button>
          </div>
        </div>
      ) : (
        <button className="atrm-button atrm-add" onClick={() => { setMessage(""); setDraft(EMPTY); }}>New skill</button>
      )}
      {message ? <div className="atrm-warning-line">{message}</div> : null}
    </section>
  );
}
