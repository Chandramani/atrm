import "@copilotkit/react-core/v2/styles.css";
import "@openuidev/react-ui/components.css";
import "./styles.css";

import React from "react";
import ReactDOM from "react-dom/client";

import App from "./App";

// One theme for the whole page: CopilotKit's components go dark when an ancestor has this class.
const dark = window.matchMedia("(prefers-color-scheme: dark)");
const applyTheme = () => document.documentElement.classList.toggle("dark", dark.matches);
applyTheme();
dark.addEventListener("change", applyTheme);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
