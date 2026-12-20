import { useCallback, useEffect, useState } from "react";
import { Link, Route, Routes, useLocation } from "react-router-dom";
import { AppDataProvider, useAppData } from "./AppData";
import { ChatRoute } from "./chat/ChatScreen";
import { CompareScreen, ComparisonScreen, TableDraft } from "./compare/CompareScreen";
import { LibraryScreen } from "./library/LibraryScreen";
import { NotebookScreen } from "./notebook/NotebookScreen";
import { CommandPalette } from "./search/CommandPalette";
import { openPalette } from "./search/palette";
import { SearchScreen } from "./search/SearchScreen";
import { SettingsScreen } from "./settings/SettingsScreen";
import { Sidebar } from "./Sidebar";
import { DeckScreen, StudyScreen } from "./study/StudyScreen";
import { Icon } from "./ui/Icon";
import { Brand } from "./ui/Logo";
import { Toasts } from "./ui/Toasts";
import { ReaderScreen } from "./viewer/ReaderScreen";

const SIDEBAR_KEY = "rag-pdf.sidebar";

function ServerBanner() {
  const { pathname } = useLocation();
  const { statusError, status } = useAppData();
  if (statusError) return <div className="banner banner--error" role="alert"><Icon name="alert" size={15} />{statusError}</div>;
  // Settings is where it is fixed; the new-chat home already says it in its setup card and under the message box.
  if (pathname !== "/settings" && pathname !== "/" && status && !status.generation?.model && !status.ollama.reachable) {
    return <div className="banner" role="status"><Icon name="alert" size={15} />Ollama isn’t running. {status.keyword_only ? "Keyword search is available." : /^(onnx|cloud|research):/.test(status.embedding_model.name ?? "") ? "Search is available." : "Answers and indexing resume when it starts."} <Link to="/settings">Details</Link></div>;
  }
  return null;
}

function storedCollapsed(): boolean {
  try { return window.localStorage.getItem(SIDEBAR_KEY) === "collapsed"; } catch { return false; }
}

function Shell() {
  const [navOpen, setNavOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(storedCollapsed);
  const location = useLocation();
  useEffect(() => { setNavOpen(false); }, [location.pathname]);
  const toggle = useCallback(() => setCollapsed((value) => {
    try { window.localStorage.setItem(SIDEBAR_KEY, value ? "expanded" : "collapsed"); } catch { /* a preference only */ }
    return !value;
  }), []);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "\\") { event.preventDefault(); toggle(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);
  const section = location.pathname.split("/")[1] || "chat";
  return (
    <div className={`app${navOpen ? " app--nav-open" : ""}${collapsed ? " app--collapsed" : ""}`} data-section={section}>
      <a className="skip-link" href="#main">Skip to content</a>
      <Sidebar onNavigate={() => setNavOpen(false)} collapsed={collapsed} onToggle={toggle} />
      <button type="button" className="app__scrim" aria-label="Close menu" tabIndex={navOpen ? 0 : -1} onClick={() => setNavOpen(false)} />
      <div className="sheet">
        <div className="mobile-bar">
          <button type="button" className="icon-button" aria-label="Open menu" aria-expanded={navOpen} onClick={() => setNavOpen(true)}><Icon name="menu" /></button>
          <Link to="/" state={{ fresh: Date.now() }} className="mobile-bar__brand"><Brand /></Link>
          <span className="mobile-bar__actions">
            <button type="button" className="icon-button" aria-label="Search everything" onClick={() => openPalette()}><Icon name="search" /></button>
            <Link className="icon-button" to="/" state={{ fresh: Date.now() }} aria-label="New chat"><Icon name="plus" /></Link>
          </span>
        </div>
        <ServerBanner />
        <main id="main" className="sheet__main">
          <div className="route" key={location.pathname}>
            <Routes>
              <Route path="/" element={<ChatRoute />} />
              <Route path="/c/:conversationId" element={<ChatRoute />} />
              <Route path="/library" element={<LibraryScreen />} />
              <Route path="/documents/:documentId" element={<ReaderRoute />} />
              <Route path="/notebook" element={<NotebookScreen />} />
              <Route path="/study" element={<StudyScreen />} />
              <Route path="/study/:deckId" element={<DeckScreen />} />
              <Route path="/compare" element={<CompareScreen />} />
              <Route path="/compare/new" element={<TableDraft />} />
              <Route path="/compare/:comparisonId" element={<ComparisonScreen />} />
              <Route path="/search" element={<SearchScreen />} />
              <Route path="/settings" element={<SettingsScreen />} />
              <Route path="*" element={
                <div className="not-found"><Icon name="file" size={28} /><h1>Nothing here</h1><p>This address doesn’t match a page.</p><Link className="button" to="/">Back to chat</Link></div>
              } />
            </Routes>
          </div>
        </main>
      </div>
      <Toasts />
      <CommandPalette />
    </div>
  );
}

/** Each document gets a fresh reader. */
function ReaderRoute() {
  const location = useLocation();
  const id = location.pathname.split("/")[2] ?? "";
  return <ReaderScreen key={id} />;
}

export function App() {
  return <AppDataProvider><Shell /></AppDataProvider>;
}
