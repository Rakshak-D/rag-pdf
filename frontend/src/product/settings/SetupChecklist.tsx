import { useCallback } from "react";
import { Link } from "react-router-dom";
import { useAppData } from "../AppData";
import { formatBytes } from "../format";
import { Icon } from "../ui/Icon";
import { useModelPull, type PullState } from "./useModelPull";

export function PullProgress({ pull, onCancel }: { pull: PullState; onCancel: () => void }) {
  return (
    <div className="pull" role="status" aria-live="polite">
      <div className="pull__row">
        <span>{pull.error ? `Could not install ${pull.name}: ${pull.error}` : pull.done ? `${pull.name} installed` : `Installing ${pull.name} — ${pull.status}`}</span>
        {!pull.done && !pull.error ? <button type="button" className="link-button" onClick={onCancel}>Cancel</button> : null}
      </div>
      {!pull.error && !pull.done ? (
        <div className="progress" aria-hidden="true"><span style={{ width: `${Math.round((pull.fraction ?? 0) * 100)}%` }} /></div>
      ) : null}
    </div>
  );
}

/** First-run guidance: only what is missing, each with the action that fixes it. */
export function SetupChecklist() {
  const { status, statusError, refreshStatus } = useAppData();
  const { pull, start, cancel } = useModelPull(useCallback(() => { void refreshStatus(); }, [refreshStatus]));
  if (statusError) {
    return <div className="setup" role="alert"><Icon name="alert" size={18} /><div><strong>RAG-PDF is not responding.</strong><p>{statusError}</p></div></div>;
  }
  if (!status) return null;
  const items: Array<{ key: string; title: string; text: string; action?: { label: string; model: string } }> = [];
  if (status.generation?.model) {
    if (!status.generation.has_key) items.push({ key: "key", title: "API key required", text: "Enter your key in Settings." });
    if (!status.keyword_only && !status.embedding_model.name) items.push({
      key: "search", title: "Choose how to search", text: "In Settings, choose a search model or enable keyword search."
    });
  } else if (!status.ollama.reachable) {
    items.push({
      key: "ollama",
      title: status.generation?.providers.length ? "Choose an answer provider" : "Start Ollama",
      text: `Use Ollama for local models or choose a cloud provider in Settings.`,
    });
  } else {
    if (!status.chat_model.name) {
      items.push(status.chat_model.configured ? {
        key: "chat", title: "Chat model missing", text: `${status.chat_model.configured} is no longer installed. Choose another model in Settings.`,
      } : {
        key: "chat", title: "Install a chat model", text: `A chat model writes the answers. ${status.recommended.chat} is a good starting point for most laptops.`,
        action: { label: `Install ${status.recommended.chat}`, model: status.recommended.chat },
      });
    }
    if (!status.keyword_only && !status.embedding_model.name) {
      items.push(status.embedding_model.configured ? {
        key: "embed", title: "Search model missing", text: `${status.embedding_model.configured} is no longer installed. Choose another in Settings to search documents.`,
      } : {
        key: "embed", title: "Install the search model", text: `${status.recommended.embedding} (about ${formatBytes(274 * 1024 * 1024)}) lets RAG-PDF find passages in your documents.`,
        action: { label: `Install ${status.recommended.embedding}`, model: status.recommended.embedding },
      });
    }
  }
  if (!items.length) return null;
  return (
    <section className="setup" aria-label="Finish setting up">
      <Icon name="alert" size={18} />
      <div className="setup__body">
        <h3>Finish setting up</h3>
        <ul>
          {items.map((item) => (
            <li key={item.key}>
              <strong>{item.title}</strong>
              <p>{item.text}</p>
              {item.action ? (
                <button type="button" className="button button--small button--primary" disabled={pull !== null && !pull.error && !pull.done}
                  onClick={() => void start(item.action!.model)}>{item.action.label}</button>
              ) : null}
            </li>
          ))}
        </ul>
        {pull ? <PullProgress pull={pull} onCancel={cancel} /> : null}
        <p className="setup__more"><Link to="/settings">Open Settings</Link> to choose other models.</p>
      </div>
    </section>
  );
}
