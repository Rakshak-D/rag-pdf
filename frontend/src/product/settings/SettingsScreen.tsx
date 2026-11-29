import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { ModelInfo, Settings } from "../api/types";
import { useAppData } from "../AppData";
import { errorText, formatBytes } from "../format";
import { Confirm } from "../ui/Dialog";
import { useTheme, type ThemeChoice } from "../theme";
import { PullProgress } from "./SetupChecklist";
import { useModelPull } from "./useModelPull";

function modelLabel(model: ModelInfo): string {
  // ":latest" is Ollama's implied default tag; dropping it keeps the label inside the field.
  const name = model.name.replace(/:latest$/, "");
  const size = formatBytes(model.size_bytes);
  return size ? `${name} · ${size}` : name;
}

const STYLES = [
  { value: 0.1, label: "Precise", help: "Sticks closely to the sources" },
  { value: 0.3, label: "Balanced", help: "Recommended" },
  { value: 0.7, label: "Creative", help: "More varied wording in general chat" },
];

export function SettingsScreen() {
  const { status, refreshStatus, documents, notify } = useAppData();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [modelName, setModelName] = useState("");
  const [pendingEmbedding, setPendingEmbedding] = useState<string | null>(null);
  const [theme, setTheme] = useTheme();
  const { pull, start, cancel } = useModelPull(useCallback(() => { void refreshStatus(); }, [refreshStatus]));

  useEffect(() => {
    api.settings().then(setSettings).catch((error: unknown) => notify(errorText(error), "error"));
    void refreshStatus();
  }, [notify, refreshStatus]);

  const save = async (changes: Partial<Settings>) => {
    try {
      setSettings(await api.updateSettings(changes));
      void refreshStatus();
      notify("Settings saved.");
    } catch (error) {
      notify(errorText(error), "error");
    }
  };

  const chatModels = status?.models.filter((model) => model.capabilities.includes("completion") && !model.capabilities.includes("embedding")) ?? [];
  const embeddingModels = status?.models.filter((model) => model.capabilities.includes("embedding")) ?? [];
  const indexed = documents.filter((doc) => doc.chunk_count > 0).length;

  return (
    <div className="settings">
      <header className="screen-header"><h1 className="screen-header__title">Settings</h1></header>
      <div className="settings__body">
        <section className="settings-section" aria-labelledby="models-heading">
          <h2 id="models-heading">Models</h2>
          <div className={status?.ollama.reachable ? "connection connection--ok" : "connection connection--error"} role="status">
            <span className="connection__dot" aria-hidden="true" />
            {status === null ? "Checking Ollama…"
              : status.ollama.reachable ? `Connected to Ollama ${status.ollama.version ?? ""} at ${status.ollama.url}`
                : `Ollama is not reachable at ${status.ollama.url}. Start Ollama, then this page updates automatically.`}
            <button type="button" className="link-button" onClick={() => void refreshStatus()}>Check again</button>
          </div>

          <div className="field-row">
            <label className="field" htmlFor="chat-model">
              <span className="field__label">Chat model</span>
              <span className="field__help">Writes the answers. Larger models answer better but need more memory.</span>
            </label>
            <select id="chat-model" value={settings?.chat_model ?? ""} disabled={!settings || !status?.ollama.reachable}
              onChange={(event) => void save({ chat_model: event.target.value || null })}>
              <option value="">Automatic{status?.chat_model.name && !settings?.chat_model ? ` (${status.chat_model.name})` : ""}</option>
              {chatModels.map((model) => <option key={model.name} value={model.name}>{modelLabel(model)}</option>)}
              {settings?.chat_model && !chatModels.some((model) => model.name === settings.chat_model)
                ? <option value={settings.chat_model}>{settings.chat_model} (not installed)</option> : null}
            </select>
          </div>

          <div className="field-row">
            <label className="field" htmlFor="embedding-model">
              <span className="field__label">Search model</span>
              <span className="field__help">Finds relevant passages in your documents. Changing it re-indexes every document in the background.</span>
            </label>
            <select id="embedding-model" value={settings?.embedding_model ?? ""} disabled={!settings || !status?.ollama.reachable}
              onChange={(event) => {
                const value = event.target.value || null;
                if (value === settings?.embedding_model) return;
                if (indexed > 0) setPendingEmbedding(value ?? "");
                else void save({ embedding_model: value });
              }}>
              <option value="">Automatic{status?.embedding_model.name && !settings?.embedding_model ? ` (${status.embedding_model.name})` : ""}</option>
              {embeddingModels.map((model) => <option key={model.name} value={model.name}>{modelLabel(model)}</option>)}
              {settings?.embedding_model && !embeddingModels.some((model) => model.name === settings.embedding_model)
                ? <option value={settings.embedding_model}>{settings.embedding_model} (not installed)</option> : null}
            </select>
          </div>

          <form className="field-row" onSubmit={(event) => { event.preventDefault(); if (modelName.trim()) void start(modelName.trim()); }}>
            <label className="field" htmlFor="install-model">
              <span className="field__label">Install a model</span>
              <span className="field__help">Any model from the Ollama library, for example {status?.recommended.chat ?? "gemma3:4b"} or {status?.recommended.embedding ?? "nomic-embed-text"}.</span>
            </label>
            <div className="inline-form">
              <input id="install-model" value={modelName} placeholder="Model name" onChange={(event) => setModelName(event.target.value)}
                disabled={!status?.ollama.reachable} spellCheck={false} autoCapitalize="off" />
              <button type="submit" className="button" disabled={!modelName.trim() || !status?.ollama.reachable || (pull !== null && !pull.done && !pull.error)}>Install</button>
            </div>
          </form>
          {pull ? <PullProgress pull={pull} onCancel={cancel} /> : null}
        </section>

        <section className="settings-section" aria-labelledby="answers-heading">
          <h2 id="answers-heading">Answers</h2>
          <fieldset className="field-row" disabled={!settings}>
            <legend className="field"><span className="field__label">Response style</span></legend>
            <div className="segmented">
              {STYLES.map((style) => (
                <label key={style.value} className={settings?.temperature === style.value ? "segmented__option segmented__option--on" : "segmented__option"}>
                  <input type="radio" name="style" value={style.value} checked={settings?.temperature === style.value}
                    onChange={() => void save({ temperature: style.value })} />
                  <span>{style.label}</span><small>{style.help}</small>
                </label>
              ))}
            </div>
          </fieldset>
          <div className="field-row">
            <label className="field" htmlFor="answer-length"><span className="field__label">Answer length limit</span></label>
            <select id="answer-length" value={settings?.max_answer_tokens ?? 1024} disabled={!settings}
              onChange={(event) => void save({ max_answer_tokens: Number(event.target.value) })}>
              <option value={512}>Short</option><option value={1024}>Medium</option><option value={2048}>Long</option><option value={4096}>Very long</option>
            </select>
          </div>
          <div className="field-row">
            <label className="field" htmlFor="sources-count">
              <span className="field__label">Passages per answer</span>
              <span className="field__help">How many passages from your documents the model reads before answering.</span>
            </label>
            <select id="sources-count" value={settings?.sources_per_answer ?? 8} disabled={!settings}
              onChange={(event) => void save({ sources_per_answer: Number(event.target.value) })}>
              {[4, 6, 8, 12, 16].map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </div>
          <div className="field-row">
            <label className="field" htmlFor="context-window">
              <span className="field__label">Model memory (context)</span>
              <span className="field__help">Larger values let the model read more at once but use more memory.</span>
            </label>
            <select id="context-window" value={settings?.context_window ?? 8192} disabled={!settings}
              onChange={(event) => void save({ context_window: Number(event.target.value) })}>
              <option value={4096}>4K — lowest memory</option><option value={8192}>8K — recommended</option>
              <option value={16384}>16K</option><option value={32768}>32K — needs a lot of memory</option>
            </select>
          </div>
          <div className="field-row">
            <label className="field" htmlFor="keep-alive">
              <span className="field__label">Keep model loaded</span>
              <span className="field__help">Keeping it loaded makes the next answer faster; unloading frees memory sooner.</span>
            </label>
            <select id="keep-alive" value={settings?.keep_alive ?? "5m"} disabled={!settings}
              onChange={(event) => void save({ keep_alive: event.target.value })}>
              <option value="0">Unload after each answer</option><option value="5m">For 5 minutes</option><option value="30m">For 30 minutes</option>
            </select>
          </div>
        </section>

        <section className="settings-section" aria-labelledby="appearance-heading">
          <h2 id="appearance-heading">Appearance</h2>
          <div className="field-row">
            <label className="field" htmlFor="theme"><span className="field__label">Theme</span></label>
            <select id="theme" value={theme} onChange={(event) => setTheme(event.target.value as ThemeChoice)}>
              <option value="system">Match system</option><option value="light">Light</option><option value="dark">Dark</option>
            </select>
          </div>
        </section>

        <section className="settings-section" aria-labelledby="storage-heading">
          <h2 id="storage-heading">Storage</h2>
          <p className="settings-section__text">Everything stays on this computer.</p>
          <dl className="facts">
            <dt>Documents</dt><dd>{documents.length} in the library</dd>
            <dt>PDF files</dt><dd><code>{status?.storage.library ?? "…"}</code></dd>
            <dt>Conversations and search index</dt><dd><code>{status?.storage.data ?? "…"}</code></dd>
            <dt>Version</dt><dd>RAG-PDF {status?.version ?? ""}</dd>
          </dl>
        </section>

        <section className="settings-section" aria-labelledby="research-heading">
          <h2 id="research-heading">Research workbench</h2>
          {status?.research_enabled ? (
            <p className="settings-section__text">The evaluation workbench for the original research experiments is available. <a href="/research/">Open the research workbench</a>.</p>
          ) : (
            <p className="settings-section__text">The evaluation workbench for the original research experiments is turned off. Start RAG-PDF with <code>--research</code> to use it.</p>
          )}
        </section>
      </div>

      <Confirm
        open={pendingEmbedding !== null}
        title="Change the search model?"
        body={<p className="dialog__text">All {indexed} indexed {indexed === 1 ? "document" : "documents"} will be re-indexed with the new model in the background. Until a document finishes, it can’t be searched.</p>}
        confirmLabel="Change and re-index"
        onCancel={() => setPendingEmbedding(null)}
        onConfirm={() => { const value = pendingEmbedding; setPendingEmbedding(null); void save({ embedding_model: value || null }); }}
      />
    </div>
  );
}
