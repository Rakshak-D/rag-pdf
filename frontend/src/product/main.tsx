import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, MemoryRouter } from "react-router-dom";
import { App } from "./App";
import { applyTheme } from "./theme";
import "./styles/tokens.css";
import "./styles/controls.css";
import "./styles/shell.css";
import "./styles/chat.css";
import "./styles/reader.css";
import "./styles/workspaces.css";

import { Connection } from "./Connection";
import { hosted } from "./engine";

const Router = hosted ? MemoryRouter : BrowserRouter;
applyTheme();
const root = document.getElementById("root");
if (!root) throw new Error("Application root element is missing");

createRoot(root).render(<StrictMode><Connection><Router><App /></Router></Connection></StrictMode>);
