import { createRoot } from "react-dom/client";
import { JobsPanel } from "../src/jobs";
import "../src/styles.css";
createRoot(document.getElementById("root")!).render(<JobsPanel call={async (path, method, body) => {
  const response = await fetch(path, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json(); if (!response.ok) throw new Error(data.error); return data;
}} onChange={() => {}} />);
