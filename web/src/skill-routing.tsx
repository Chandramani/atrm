import type { Skill } from "./skills";
export const GENERAL = "__general__";
export function SkillRouting({ route, skills, override, change, choose, busy }: {route?: any; skills: (Pick<Skill, "name" | "description"> & {tools?: string[] | null})[]; override: string | null; change: (value: string | null) => void; choose: (request: string, skill: string) => void; busy: boolean}) {
  const selected = skills.find(s => s.name === override);
  const scope = override ? override === GENERAL ? null : selected?.tools : route?.tools;
  return <section className="atrm-routing" aria-label="Workflow routing">
    <label>Workflow <select aria-label="Workflow override" disabled={busy} value={override ?? ""} onChange={e => change(e.target.value || null)}>
      <option value="">Automatic for each request</option><option value={GENERAL}>General assistant (manual)</option>
      {skills.map(s => <option key={s.name} value={s.name}>{s.name} (manual)</option>)}
    </select></label>
    <p>{override ? `Manual override: ${override === GENERAL ? "general assistant" : override}. Applies to the next request until changed.` : route?.skill ? `${route.status === "manual" ? "Last manual workflow" : route.status === "chosen" ? "Chosen workflow" : "Automatic workflow"}: ${route.skill}` : "Automatic routing is on. Clear requests select an existing workflow."}</p>
    {route?.status === "clarify" && <div role="group" aria-label="Choose a workflow"><p>{route.message}</p>{override && <p>A manual override is selected. Restate the task to use it, or return to Automatic to choose for the pending request.</p>}{route.choices?.map((row: any) => <div key={row.name}><button className="atrm-button" disabled={busy || !!override} onClick={() => choose(route.request_id, row.name)}>{row.name}</button><span> {row.description}</span><details><summary>Scope for {row.name}</summary><p>{row.tools?.length ? row.tools.join(", ") : "Unrestricted tool catalog; existing approvals still apply."}</p></details></div>)}</div>}
    <details><summary>Workflow scope and routing limits</summary><p>Routing grants no permissions and changes no approvals. Automatic matching is conservative and local; custom skills are available through the manual override. General mode uses the ordinary assistant tool catalog.</p>{scope?.length ? <p>Last selected scope: {scope.join(", ")}</p> : scope === null || Array.isArray(scope) ? <p>Unrestricted tool catalog; existing approvals still apply.</p> : <p>Scope appears here after selection; inspect a skill before choosing it.</p>}</details>
  </section>;
}
