import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, createMemoryRouter, RouterProvider } from "react-router-dom";
import { App } from "./App";
import { applyTheme } from "./theme";
import "./styles/tokens.css";
import "./styles/controls.css";
import "./styles/shell.css";
import "./styles/chat.css";
import "./styles/rich.css";
import "./styles/math.css";
import "./styles/reader.css";
import "./styles/workspaces.css";

import { Connection } from "./Connection";
import { hosted } from "./engine";

// A copied or middle-clicked link must never send a document ID or search to the host.
const router = hosted ? createMemoryRouter([{ path: "*", element: <App /> }]) : null;
if (router) router.createHref = () => "/";
applyTheme();
const root = document.getElementById("root");
if (!root) throw new Error("Application root element is missing");

createRoot(root).render(<StrictMode><Connection>
  {router ? <RouterProvider router={router} /> : <BrowserRouter><App /></BrowserRouter>}
</Connection></StrictMode>);
