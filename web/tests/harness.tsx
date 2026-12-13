import { createRoot } from "react-dom/client";
import { Approval, ToolCard } from "../src/cards";
import { JobsPanel } from "../src/jobs";
import "../src/styles.css";
const chatCards = <div style={{ padding: 24 }}><Approval interrupt={{metadata: {tool: "jobs_collect", arguments: {search_id: "internal-search", plan: {sources: [{adapter: "himalayas", query: {keyword: "Python"}}], limits: {requests: 3, records: 20, pages: 3, wait_seconds: 90, request_timeout: 15}}}}}} onAnswer={() => {}} /><ToolCard name="jobs_collect" parameters={{}} status="complete" result={JSON.stringify({status: "limited", requests: 1, records: 20, sources: {himalayas: {status: "partial", records: 20, warnings: ["collection_limit_reached"]}}})} /><ToolCard name="jobs_shortlist" parameters={{}} status="complete" result={JSON.stringify({jobs: [{id: "internal-job", titles: ["Engineer"], companies: ["Authored"], verdict: "needs_review", unknown_fields: ["description"], constraints: [], sources: []}]})} /></div>;
createRoot(document.getElementById("root")!).render(location.search.includes("cards") ? chatCards : <JobsPanel call={async (path, method, body) => {
  const response = await fetch(path, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json(); if (!response.ok) throw new Error(data.error); return data;
}} onChange={() => {}} />);
