import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "./styles/global.css";
import "./styles/chat-first.css";
import "./styles/product-foundation.css";
import "./features/chat/chat-workspace.css";
import "./features/chat/reading-desk.css";
import "./features/artifacts/results.css";

const root = document.getElementById("root");
if (!root) throw new Error("Application root element is missing");

// The research workbench is served at /research/ beside the RAG-PDF application.
createRoot(root).render(<StrictMode><BrowserRouter basename="/research"><App /></BrowserRouter></StrictMode>);
