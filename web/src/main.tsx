import "@copilotkit/react-core/v2/styles.css";
import "./styles.css";

import React from "react";
import ReactDOM from "react-dom/client";

import App from "./App";
import { applyTheme } from "./theme";

// Light unless dark was chosen in Settings.
let chosen: string | null = null;
try { chosen = (window.localStorage.getItem("atrm-theme") ?? window.localStorage.getItem("son-of-anton-theme")); } catch { /* storage may be unavailable */ }
applyTheme(chosen === "dark");

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
