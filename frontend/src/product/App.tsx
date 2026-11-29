import { useEffect, useState } from "react";
import { Link, Route, Routes, useLocation } from "react-router-dom";
import { AppDataProvider, useAppData } from "./AppData";
import { ChatScreen } from "./chat/ChatScreen";
import { LibraryScreen } from "./library/LibraryScreen";
import { SettingsScreen } from "./settings/SettingsScreen";
import { Sidebar } from "./Sidebar";
import { Icon } from "./ui/Icon";
import { Toasts } from "./ui/Toasts";
import { DocumentScreen } from "./viewer/DocumentScreen";

function ServerBanner() {
  const { statusError, status } = useAppData();
  if (statusError) return <div className="banner banner--error" role="alert">{statusError}</div>;
  if (status && !status.ollama.reachable) {
    return <div className="banner" role="status">Ollama is not running, so answers and document indexing are paused. <Link to="/settings">Details</Link></div>;
  }
  return null;
}

function Shell() {
  const [navOpen, setNavOpen] = useState(false);
  const location = useLocation();
  useEffect(() => { setNavOpen(false); }, [location.pathname]);
  const viewer = location.pathname.startsWith("/documents/");
  return (
    <div className={`shell${navOpen ? " shell--nav-open" : ""}${viewer ? " shell--viewer" : ""}`}>
      <a className="skip-link" href="#main">Skip to content</a>
      <Sidebar onNavigate={() => setNavOpen(false)} />
      <button type="button" className="shell__scrim" aria-label="Close menu" tabIndex={navOpen ? 0 : -1} onClick={() => setNavOpen(false)} />
      <div className="shell__main">
        <div className="mobile-bar">
          <button type="button" className="icon-button" aria-label="Open menu" aria-expanded={navOpen} onClick={() => setNavOpen(true)}><Icon name="menu" /></button>
          <span className="brand"><span className="brand__mark" aria-hidden="true">R</span>RAG-PDF</span>
          <Link className="icon-button" to="/" aria-label="New chat"><Icon name="plus" /></Link>
        </div>
        <ServerBanner />
        <main id="main" className="shell__content">
          <Routes>
            <Route path="/" element={<ChatScreen />} />
            <Route path="/c/:conversationId" element={<ChatScreen />} />
            <Route path="/library" element={<LibraryScreen />} />
            <Route path="/documents/:documentId" element={<DocumentScreen />} />
            <Route path="/settings" element={<SettingsScreen />} />
            <Route path="*" element={
              <div className="not-found"><h1>Page not found</h1><p>This page doesn’t exist.</p><Link className="button" to="/">Go to chat</Link></div>
            } />
          </Routes>
        </main>
      </div>
      <Toasts />
    </div>
  );
}

export function App() {
  return <AppDataProvider><Shell /></AppDataProvider>;
}
