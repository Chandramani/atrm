import { createRoot } from "react-dom/client";
import { Approval, ToolCard, Session } from "../src/cards";
import { WorkspacePanel } from "../src/workspace";
import { JobsPanel } from "../src/jobs";
import "../src/styles.css";
const chatCards = <div style={{ padding: 24 }}><Approval interrupt={{metadata: {tool: "jobs_collect", arguments: {search_id: "internal-search", plan: {sources: [{adapter: "himalayas", query: {keyword: "Python"}}], limits: {requests: 3, records: 20, pages: 3, wait_seconds: 90, request_timeout: 15}}}}}} onAnswer={() => {}} /><ToolCard name="jobs_collect" parameters={{}} status="complete" result={JSON.stringify({status: "limited", requests: 1, records: 20, sources: {himalayas: {status: "partial", records: 20, warnings: ["collection_limit_reached"]}}})} /><ToolCard name="jobs_shortlist" parameters={{}} status="complete" result={JSON.stringify({jobs: [{id: "internal-job", titles: ["Engineer"], companies: ["Authored"], verdict: "needs_review", unknown_fields: ["description"], constraints: [], sources: []}]})} /></div>;
const callApi = async (path: string, method?: string, body?: unknown) => {
  const response = await fetch(path, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json(); if (!response.ok) throw new Error(data.error); return data;
};
const memory = {id: "internal-memory", text: "Use morning meetings", kind: "fact", origin: "user", generation: 1};
const contextCards = <Session.Provider value={{outside: null, ask: () => {}, openControls: area => { document.title = `Opened ${area}`; }}}><div style={{padding: 24}}><Approval interrupt={{metadata: {tool: "memory_correct", arguments: {expected_memory: memory, text: "Use afternoon meetings"}}}} onAnswer={() => {}} /><ToolCard name="recovery_review" parameters={{}} status="complete" result={JSON.stringify({status: "needs_user_inspection", outcome: "unknown", effects: "No release or retry performed"})} /></div></Session.Provider>;
const contextArea = location.search.includes("recovery") ? "recovery" : "memory";
createRoot(document.getElementById("root")!).render(location.search.includes("context-cards") ? contextCards : location.search.includes("context") ? <WorkspacePanel area={contextArea} call={callApi} onChange={() => {}} onChat={() => {document.title = `Chat ${contextArea}`;}} /> : location.search.includes("cards") ? chatCards : <JobsPanel call={callApi} onChange={() => {}} />);
