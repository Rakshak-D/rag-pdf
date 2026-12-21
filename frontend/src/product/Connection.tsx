import { useEffect, useState, type ReactNode } from "react";
import { disconnect, engineFetch, hosted, pair, requestPairingCode } from "./engine";
import { Brand } from "./ui/Logo";
import "./styles/connection.css";

export function Connection({ children }: { children: ReactNode }) {
  const [connected, setConnected] = useState(false);
  const [requested, setRequested] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!connected) return;
    const timer = setInterval(() => {
      void engineFetch("/api/health", { signal: AbortSignal.timeout(8000) })
        .catch(() => { location.replace("/"); });
    }, 30000);
    const restore = (event: PageTransitionEvent) => { if (event.persisted) location.replace("/"); };
    const leave = () => { void disconnect(false); };
    window.addEventListener("pagehide", leave);
    window.addEventListener("pageshow", restore);
    return () => { clearInterval(timer); window.removeEventListener("pagehide", leave); window.removeEventListener("pageshow", restore); };
  }, [connected]);

  // A hard reload can cancel pagehide's DELETE. Reprint only in the local
  // terminal. Requesting a code neither grants access nor evicts another tab.
  useEffect(() => {
    if (!hosted || connected || performance.getEntriesByType("navigation")
      .every(entry => (entry as PerformanceNavigationTiming).type !== "reload")) return;
    let active = true;
    void requestPairingCode().then(ok => { if (active) setRequested(ok); }).catch(() => {});
    return () => { active = false; };
  }, [connected]);

  if (connected || /^(127\.0\.0\.1|localhost|\[::1\])$/.test(location.hostname)) return children;
  return <main className="pairing">
    <section>
      <header><Brand /><span role="status">{busy ? "Connecting…" : "Disconnected"}</span></header>
      <h1>Connect your library</h1>
      <p>This page runs in your browser. Start the engine on this computer to read your PDFs and use Ollama.</p>
      {hosted ? <form autoComplete="off" onSubmit={async event => {
        event.preventDefault();
        setRequested(false);
        const field = event.currentTarget.querySelector("input")!;
        const code = field.value;
        field.value = "";
        setBusy(true);
        setError("");
        try {
          if (await pair(code)) setConnected(true);
          else setError("Code expired or already used. Try the latest code in the terminal or restart the engine.");
        } catch {
          setError("Engine unreachable. Check that it’s running and allow local network access for this site.");
        } finally { setBusy(false); }
      }}>
        <p>In PowerShell, run this from the project folder.</p>
        <code>.\start-hosted.cmd</code>
        <label htmlFor="code">Pairing code from the terminal</label>
        <div><input id="code" type="password" autoComplete="off" required maxLength={24} minLength={24}
          spellCheck={false} disabled={busy} /><button className="button button--primary" disabled={busy}>Connect</button></div>
        <button type="button" className="button" disabled={busy} onClick={async () => {
          setBusy(true);
          setError("");
          setRequested(false);
          try {
            if (await requestPairingCode()) setRequested(true);
            else setError("Restart the updated local engine and try again.");
          } catch {
            setError("Check that the engine is running and allow local network access for this site.");
          } finally { setBusy(false); }
        }}>Show code in terminal</button>
        {requested && <p role="status">Enter the latest code shown in the engine terminal.</p>}
        {error && <p role="alert">{error}</p>}
        <small>Connecting lets this site read and change your local data for up to two hours. Allow local network access only on your own computer. For private documents, use the fully local app.</small>
      </form> : <p>Pairing is disabled on this domain.</p>}
      <a href="https://github.com/Rakshak-D/rag-pdf#license" target="_blank" rel="noreferrer">Source and license ↗</a>
      <a href="https://github.com/Rakshak-D/rag-pdf#quick-start" target="_blank" rel="noreferrer">Setup and local-only instructions ↗</a>
    </section>
  </main>;
}
