import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import { applyTheme } from "./theme";
import "./styles/tokens.css";
import "./styles/controls.css";
import "./styles/shell.css";
import "./styles/chat.css";
import "./styles/reader.css";
import "./styles/workspaces.css";

applyTheme();
const root = document.getElementById("root");
if (!root) throw new Error("Application root element is missing");

createRoot(root).render(<StrictMode><BrowserRouter><App /></BrowserRouter></StrictMode>);
