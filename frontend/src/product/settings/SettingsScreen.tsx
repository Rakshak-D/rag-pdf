import { BackupPanel } from "./BackupPanel";
import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { api } from "../api/client";
import type { Generation, ModelInfo, Settings, ThinkingChoice, VisionStatus } from "../api/types";
import { MemorySection } from "./MemorySection";
import { SearchSection } from "./SearchSection";
import { useAppData } from "../AppData";
import { errorText, formatBytes } from "../format";
import { Header } from "../ui/Header";
import { Icon } from "../ui/Icon";
import { Select, type SelectOption } from "../ui/Select";
import { useTheme, type ThemeChoice } from "../theme";
import { PullProgress } from "./SetupChecklist";
import { useModelPull } from "./useModelPull";

const STYLES = [
  { value: 0.1, label: "Precise", help: "Close to the sources" },
  { value: 0.3, label: "Balanced", help: "Recommended" },
  { value: 0.7, label: "Creative", help: "Varied wording in general chat" },
];
const SECTIONS = [["models", "Models"], ["search", "Search"], ["answers", "Answers"], ["memory", "Memory"], ["appearance", "Appearance"], ["storage", "Storage"]] as const;
const THINKING: Record<ThinkingChoice, string> = { off: "Off", on: "On", low: "Low", medium: "Medium", high: "High", max: "Maximum" };

function modelOptions(models: ModelInfo[], configured: string | null, automatic: string | null): Array<SelectOption<string>> {
  const options: Array<SelectOption<string>> = [{ value: "", label: automatic ? `Automatic (${automatic.replace(/:latest$/, "")})` : "Automatic" }];
  for (const model of models) options.push({ value: model.name, label: model.name.replace(/:latest$/, ""), hint: model.parameter_size || formatBytes(model.size_bytes) });
  if (configured && !models.some((model) => model.name === configured)) options.push({ value: configured, label: `${configured} (not installed)` });
  return options;
}

function Row({ label, help, htmlFor, children, id }: { label: string; help?: ReactNode; htmlFor?: string; children: ReactNode; id?: string }) {
  return (
    <div className="setting">
      <div className="setting__text">
        {htmlFor ? <label className="setting__label" htmlFor={htmlFor} id={id}>{label}</label> : <span className="setting__label" id={id}>{label}</span>}
        {help ? <span className="setting__help">{help}</span> : null}
      </div>
      <div className="setting__control">{children}</div>
    </div>
  );
}

function visionOptions(vision: VisionStatus | null, configured: string | null): Array<SelectOption<string>> {
  const short = (name: string) => name.replace(/:latest$/, "");
  const automatic = !configured && vision?.model ? `Automatic (${short(vision.model)})` : "Automatic";
  const options: Array<SelectOption<string>> = [{ value: "", label: automatic }];
  for (const model of vision?.models ?? []) {
    options.push({ value: model.name, label: short(model.name),
      hint: model.reads_images === true ? "Reads images" : model.reads_images === false ? "Failed the image test" : "Not tested yet" });
  }
  if (configured && !vision?.models.some((model) => model.name === configured)) options.push({ value: configured, label: `${configured} (cannot take images)` });
  return options;
}

function GenerationForm({ current, slot = "generation", onSaved }: {
  current: Generation; slot?: "generation" | "vision" | "embedding"; onSaved?: () => void;
}) {
  const search = slot === "embedding";
  const vision = slot === "vision";
  const label = search ? "Embedding provider" : vision ? "Figure provider" : "Answer provider";
  const { refreshStatus, notify, status } = useAppData();
  const [provider, setProvider] = useState(current.provider);
  const [model, setModel] = useState(current.model);
  const [secret, setSecret] = useState("");
  const [metadata, setModels] = useState<Record<string, string>>({});
  const models = Object.keys(metadata);
  const [busy, setBusy] = useState(false);
  const profile = current.profiles?.[provider];
  const saved = profile?.has_key ?? (provider === current.provider && current.has_key);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [result, setResult] = useState("");
  const local = provider === "Ollama";

  async function submit(discover: boolean, remove = false) {
    if (busy) return;
    setConfirmRemove(false);
    setResult("");
    setBusy(true);
    try {
      const credentials = { provider, slot, key: remove ? "" : secret.trim(), refresh: true };
      if (discover) {
        const ids = await api.discover(credentials);
        setModels(ids);
        setResult(Object.keys(ids).length ? "Connected. Model access can vary." : "Connected. No models listed.");
      } else {
        await api.generation({ ...credentials, remove_key: remove, model: model.trim(), authorize_indexing: search, authorize_regions: vision });
        onSaved?.();
        setSecret("");
        setModels({});
        const updated = await refreshStatus(true);
        if (!updated) notify("Saved. Reload to check the current selection.", "error");
        else notify(remove ? "Key removed." : local ? "Local selection restored. Saved keys kept." :
          search ? "Cloud indexing enabled." : "Saved. No test request sent.");
      }
    } catch (error) {
      setResult(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <Row label={label} id={slot + "-label"} help={provider !== current.provider ? `Currently using ${current.provider}.` : ""}>
      <Select label={label} labelledBy={slot + "-label"} value={provider} disabled={busy}
        options={["Ollama", ...current.providers].map(value => ({ value, label: search && value === "Ollama" ? "Off" : value }))}
        onChange={value => {
          setProvider(value);
          setSecret("");
          setModels({});
          setResult("");
          setConfirmRemove(false);
          setModel(current.profiles?.[value]?.model ?? (value === current.provider ? current.model : ""));
        }} />
    </Row>
    {!local && <>
      <Row label="API key" htmlFor={slot + "-key"}
        help={<span role="status">{result || (profile?.unavailable ? "Saved key unavailable. Replace it or check your Windows account." :
          saved ? current.persistent ? "Saved for this provider under your Windows account." : "Saved until the engine stops." :
          current.persistent ? "Not configured. Windows protects saved keys." : "Not configured. Keys last until the engine stops.")}</span>}>
        <span className="inline-form">
          <input id={slot + "-key"} type="password" autoComplete="off" disabled={busy} value={secret}
            placeholder={saved ? "Replace saved key" : "Enter key"} onChange={event => { setSecret(event.target.value); setModels({}); setResult(""); setConfirmRemove(false); }} />
          <button className="button" disabled={busy || (!saved && !secret.trim())} onClick={() => void submit(true)}>
            {busy ? "Working…" : models.length ? "Refresh" : "List models"}
          </button>
        </span>
      </Row>
      {(saved || profile?.unavailable) && !secret && <Row label={confirmRemove ? "Remove this key?" : "Saved key"}
        help={confirmRemove ? (provider === current.provider ? (search ? "Turn off cloud indexing and remove this key." : "Return to Ollama and remove this key.") :
          "The active provider will stay selected.") : "Switching providers keeps this key."}>
        <span className="inline-form">
          {confirmRemove && <button className="button" disabled={busy} onClick={() => setConfirmRemove(false)}>Cancel</button>}
          <button className="button" disabled={busy} onClick={() => confirmRemove ? void submit(false, true) : setConfirmRemove(true)}>
            {confirmRemove ? "Confirm removal" : "Remove key"}
          </button>
        </span>
      </Row>}
      <Row label="Model ID" htmlFor={slot + "-model"} help={models.includes(model) && metadata[model] || (model && models.length && !models.includes(model) ? "ID not listed. Check access before use." : `Choose a model that supports ${search ? "embeddings" : vision ? "image input" : "chat"}. Listing models does not test access.`)}>
        <span className="inline-form">
          <input id={slot + "-model"} list={slot + "-models"} disabled={busy} value={model} spellCheck={false}
            autoCapitalize="off" onChange={event => setModel(event.target.value)} />
          <datalist id={slot + "-models"}>{models.map(id => <option key={id} value={id} label={metadata[id] || id} />)}</datalist>
        </span>
      </Row>
      {!search && !vision && !status?.ollama.reachable && !status?.keyword_only && !status?.embedding_model.name &&
        <p className="setting__note"><a href="#settings-search">Use keyword search</a> to index documents without Ollama.</p>}
    </>}
    {(!local || current.provider !== "Ollama") &&
      <Row label={local ? "Local models" : "Cloud requests"}
        help={local ? (search ? "Pause cloud indexing and use keyword search if active. Keep saved keys." : "Return to your local model selection.") :
          search ? `${provider} receives all indexed text, including existing documents, captions and search queries. Indexing and queries can incur charges.` :
          vision ? `${provider} receives selected image regions, nearby text, questions and history. Each image request may incur charges.` :
          `${provider} receives questions, chat history and relevant text, including selected passages and notes. Study and Compare can make multiple paid requests. Images use the figure provider.`}>
        <button className="button button--primary" disabled={busy || (!local && (!model.trim() || (!saved && !secret.trim())))}
          onClick={() => void submit(false)}>{local ? (search ? "Turn off cloud indexing" : "Use Ollama") : search ? "Index with provider" : vision ? "Allow selected images" : "Save provider"}</button>
      </Row>}
  </>;
}


export function SettingsScreen() {
  const { status, refreshStatus, documents, notify } = useAppData();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [download, setDownload] = useState("");
  const [changing, setChanging] = useState(false);
  const changeRuntime = async (action: "start" | "stop") => {
    setChanging(true);
    try { await api.runtime(action); }
    catch (error) { notify(errorText(error), "error"); }
    finally { await refreshStatus(); setChanging(false); }
  };
  const [modelName, setModelName] = useState("");
  const [showPaths, setShowPaths] = useState(false);
  const [theme, setTheme] = useTheme();
  const [vision, setVision] = useState<VisionStatus | null>(null);
  const visionRequest = useRef(0);
  const refreshVision = useCallback(() => {
    const ticket = ++visionRequest.current;
    api.vision().then(value => { if (ticket === visionRequest.current) setVision(value); })
      .catch(() => { if (ticket === visionRequest.current) setVision(null); });
  }, []);
  const settingsRequest = useRef(0);
  const writes = useRef(Promise.resolve());
  const reloadSettings = useCallback(() => {
    const ticket = ++settingsRequest.current;
    void writes.current.then(() => api.settings()).then(value => {
      if (ticket === settingsRequest.current) setSettings(value);
    }).catch((error: unknown) => notify(errorText(error), "error"));
  }, [notify]);
  const { pull, start, cancel } = useModelPull(useCallback(() => { void refreshStatus(); }, [refreshStatus]));

  const refreshProgress = useCallback(() => { void refreshStatus(); }, [refreshStatus]);

  useEffect(() => {
    reloadSettings();
    void refreshStatus();
    refreshVision();
  }, [reloadSettings, refreshStatus, refreshVision]);

  const save = async (changes: Partial<Settings>) => {
    if (changes.keyword_only !== undefined) {
      setSettings(current => current ? { ...current, ...changes } : current);
    }
    const ticket = ++settingsRequest.current;
    writes.current = writes.current.then(async () => {
      try {
        const updated = await api.updateSettings(changes);
        if (ticket === settingsRequest.current) setSettings(updated);
        void refreshStatus(true);
        refreshVision();
        notify("Saved.");
      } catch (error) {
        if (ticket === settingsRequest.current) reloadSettings();
        notify(errorText(error), "error");
      }
    });
    await writes.current;
  };
  const copy = async (text: string) => {
    try { await navigator.clipboard.writeText(text); notify("Copied."); } catch { notify("Copying is blocked in this browser.", "error"); }
  };

  const chatModels = status?.models.filter((model) => model.capabilities.includes("completion") && !model.capabilities.includes("embedding")) ?? [];
  const indexed = documents.filter((doc) => doc.chunk_count > 0).length;
  const offline = !settings || !status?.ollama.reachable;
  const thinkingOptions = chatModels.find((model) => model.name === status?.chat_model.name)?.thinking_options ?? [];

  return (
    <div className="screen settings">
      <Header title="Settings" />
      <div className="screen__body">
        <div className="settings__layout" style={{ "--content": "1000px" } as CSSProperties}>
          <nav className="settings__index" aria-label="Settings sections">
            {SECTIONS.map(([id, label]) => <a key={id} href={`#settings-${id}`} className="settings__index-link">{label}</a>)}
          </nav>
          <div className="settings__sections">
            <section className="settings-section" id="settings-models" aria-labelledby="models-heading">
              <h2 id="models-heading">Models</h2>
              {status?.generation?.providers.length ? <GenerationForm current={status.generation}
                key={JSON.stringify(status.generation)} /> : null}
              <div className={`connection connection--${status === null ? "unknown" : status.ollama.reachable ? "ok" : status.generation?.model || status.runtime === "missing" ? "unknown" : "error"}`} role="status">
                <span className="connection__dot" aria-hidden="true" />
                <span className="connection__text">{status === null ? "Checking Ollama…"
                  : status.runtime === "starting" ? "Starting Ollama…"
                  : status.runtime === "unhealthy" ? "Ollama is not responding."
                  : status.ollama.reachable ? `Ollama ${status.ollama.version ?? ""} is running`
                    : status.runtime === "missing" ? "Ollama is not installed." : "Ollama isn’t running."}</span>
                {status?.runtime === "stopped" || status?.runtime === "managed" || status?.runtime === "unhealthy"
                  ? <button type="button" disabled={changing} className="link-button"
                      onClick={() => void changeRuntime(status.runtime === "stopped" ? "start" : "stop")}>
                      {status.runtime === "stopped" ? "Start Ollama" : "Stop Ollama"}</button>
                  : <button type="button" className="link-button" onClick={() => void refreshStatus()}>Check again</button>}
              </div>
              {!status?.generation?.model && <Row label="Chat model" help="Writes answers, titles, overviews, cards and table values." id="chat-model-label">
                <Select label="Chat model" labelledBy="chat-model-label" value={settings?.chat_model ?? ""} disabled={offline}
                  options={modelOptions(chatModels, settings?.chat_model ?? null, settings?.chat_model ? null : status?.chat_model.name ?? null)}
                  onChange={(value) => void save({ chat_model: value || null })} />
              </Row>}
              {status?.vision_provider?.providers.length ? <details className="provider-options">
                <summary>Cloud vision{status.vision_provider.model ? " · " + status.vision_provider.provider : ""}</summary>
                <GenerationForm current={status.vision_provider} slot="vision" onSaved={refreshVision}
                  key={JSON.stringify(status.vision_provider)} />
              </details> : null}
              {!status?.vision_provider?.model && <Row label="Figure model" help="Looks at pictures you select in a PDF. Each model is first tested on a small image." id="vision-model-label">
                <Select label="Figure model" labelledBy="vision-model-label" value={settings?.vision_model ?? ""} disabled={offline}
                  options={visionOptions(vision, settings?.vision_model ?? null)}
                  onChange={(value) => void save({ vision_model: value || null })} />
              </Row>}
              {vision && !vision.cloud && !vision.models.length ? (
                <p className="setting__note">No installed model can take images. Install a vision model, such as lfm3-vl, below.</p>
              ) : null}
              {vision?.models.some((model) => model.reads_images === false) ? (
                <p className="setting__note">
                  {vision.models.filter((model) => model.reads_images === false).map((model) => model.name.replace(/:latest$/, "")).join(", ")} lists
                  image support but could not read the test image, so figures are not sent to it.{" "}
                  <button type="button" className="link-button" onClick={() => void api.recheckVision().then(refreshVision)}>Test again next time</button>
                </p>
              ) : null}
              <form onSubmit={(event) => { event.preventDefault(); if (modelName.trim()) void start(modelName.trim()); }}>
                <Row label="Install a model" help={`From the Ollama library, for example ${status?.recommended.chat ?? "gemma3:4b"}.`} htmlFor="install-model">
                  <span className="inline-form">
                    <input id="install-model" value={modelName} placeholder="Model name" onChange={(event) => setModelName(event.target.value)}
                      disabled={!status?.ollama.reachable} spellCheck={false} autoCapitalize="off" />
                    <button type="submit" className="button" disabled={!modelName.trim() || !status?.ollama.reachable || (pull !== null && !pull.done && !pull.error)}>Install</button>
                  </span>
                </Row>
              </form>
              {pull ? <PullProgress pull={pull} onCancel={cancel} /> : null}
            </section>

            <SearchSection status={status} settings={settings} indexed={indexed} disabled={!settings || !status?.search_models?.length}
              onSave={(changes) => void save(changes)} onRefresh={refreshProgress}>
              {status?.compact_available && <details className="provider-options">
                <summary>Local CPU models</summary>
                {[["onnx:all-MiniLM-L6-v2", "MiniLM", "23 MB · Lower memory use"], ["onnx:bge-small-en-v1.5", "BGE Small", "34 MB · Longer passages"]].map(([id, title, help]) => {
                  if (!id || !title || !help) return null;
                  const installed = status.search_models?.some(item => item.name === id);
                  return <Row key={id} label={title} help={help}>
                    <button type="button" className="button" disabled={!!download || (settings?.embedding_model === id && !settings.keyword_only)}
                      onClick={async () => {
                        if (installed) return save({ embedding_model: id, keyword_only: false, retrieval_mode: "text" });
                        setDownload(id);
                        try { await api.installEncoder(id); await refreshStatus(); }
                        catch (error) { notify(errorText(error), "error"); }
                        finally { setDownload(""); }
                      }}>{download === id ? "Downloading…" : installed ? settings?.embedding_model === id && !settings.keyword_only ? "In use" : "Use model" : "Download"}</button>
                  </Row>;
                })}
              </details>}
              {status?.cloud_search?.providers.length ? <details className="provider-options">
                <summary>Cloud embeddings{status.cloud_search.model ? " · " + status.cloud_search.provider : ""}</summary>
                <GenerationForm current={status.cloud_search} slot="embedding" key={JSON.stringify(status.cloud_search)}
                  onSaved={reloadSettings} />
              </details> : null}
              {status?.search_failure && <p className="setting__note" role="alert">{status.search_failure}</p>}
            </SearchSection>

            <section className="settings-section" id="settings-answers" aria-labelledby="answers-heading">
              <h2 id="answers-heading">Answers</h2>
              <Row label="Style" id="style-label">
                <div className="segmented" role="radiogroup" aria-labelledby="style-label">
                  {STYLES.map((style) => (
                    <label key={style.value} className={settings?.temperature === style.value ? "segmented__option segmented__option--on" : "segmented__option"} data-tip={style.help}>
                      <input type="radio" name="style" value={style.value} checked={settings?.temperature === style.value} disabled={!settings}
                        onChange={() => void save({ temperature: style.value })} />
                      <span>{style.label}</span>
                    </label>
                  ))}
                </div>
              </Row>
              {thinkingOptions.length > 1 ? (
                <Row label="Thinking" help="The model reasons before answering: slower, sometimes more accurate. Each chat can change it." id="thinking-label">
                  <Select label="Thinking" labelledBy="thinking-label" value={settings?.thinking ?? "off"} disabled={!settings}
                    options={thinkingOptions.map((value) => ({ value, label: THINKING[value] }))}
                    onChange={(value) => void save({ thinking: value })} />
                </Row>
              ) : null}
              <Row label="Length limit" id="length-label">
                <Select label="Answer length limit" labelledBy="length-label" value={settings?.max_answer_tokens ?? 1024} disabled={!settings}
                  options={[{ value: 512, label: "Short" }, { value: 1024, label: "Medium" }, { value: 2048, label: "Long" }, { value: 4096, label: "Very long" }]}
                  onChange={(value) => void save({ max_answer_tokens: value })} />
              </Row>
              <Row label="Passages per answer" help="How many passages the model reads before answering." id="sources-label">
                <Select label="Passages per answer" labelledBy="sources-label" value={settings?.sources_per_answer ?? 8} disabled={!settings}
                  options={[4, 6, 8, 12, 16].map((value) => ({ value, label: String(value) }))} onChange={(value) => void save({ sources_per_answer: value })} />
              </Row>
              <Row label="Model memory" help="More lets the model read more at once, and uses more memory." id="context-label">
                <Select label="Model memory (context)" labelledBy="context-label" value={settings?.context_window ?? 8192} disabled={!settings}
                  options={[{ value: 4096, label: "4K", hint: "Least memory" }, { value: 8192, label: "8K", hint: "Recommended" },
                    { value: 16384, label: "16K" }, { value: 32768, label: "32K", hint: "Needs a lot of memory" }]}
                  onChange={(value) => void save({ context_window: value })} />
              </Row>
              <Row label="Keep model loaded" help="Loaded, the next answer starts faster." id="keep-label">
                <Select label="Keep model loaded" labelledBy="keep-label" value={settings?.keep_alive ?? "5m"} disabled={!settings}
                  options={[{ value: "0", label: "Unload after each answer" }, { value: "5m", label: "For 5 minutes" }, { value: "30m", label: "For 30 minutes" }]}
                  onChange={(value) => void save({ keep_alive: value })} />
              </Row>
            </section>

            <MemorySection enabled={settings?.memory_enabled ?? false} onEnabled={(value) => void save({ memory_enabled: value })} />

            <section className="settings-section" id="settings-appearance" aria-labelledby="appearance-heading">
              <h2 id="appearance-heading">Appearance</h2>
              <Row label="Theme" id="theme-label">
                <div className="theme-picker" role="radiogroup" aria-labelledby="theme-label">
                  {([["system", "System"], ["light", "Light"], ["dark", "Dark"]] as Array<[ThemeChoice, string]>).map(([value, label]) => (
                    <label key={value} className={`theme-option theme-option--${value}${theme === value ? " theme-option--on" : ""}`}>
                      <input type="radio" name="theme" value={value} checked={theme === value} onChange={() => setTheme(value)} />
                      <span className="theme-option__swatch" aria-hidden="true"><i /><i /></span>
                      <span>{label}</span>
                    </label>
                  ))}
                </div>
              </Row>
            </section>

            <section className="settings-section" id="settings-storage" aria-labelledby="storage-heading">
              <h2 id="storage-heading">Storage</h2>
              <Row label="On this computer" help="Stored locally. Cloud features send selected content to your provider.">
                <span className="setting__value">{documents.length} {documents.length === 1 ? "document" : "documents"}</span>
              </Row>
              <div className="setting setting--disclosure">
                <button type="button" className="link-button" aria-expanded={showPaths} onClick={() => setShowPaths((value) => !value)}>
                  <Icon name="folder" size={14} />{showPaths ? "Hide file locations" : "Show file locations"}
                </button>
                {showPaths ? (
                  <dl className="paths">
                    {[["PDF files", status?.storage.library], ["Conversations, notes and index", status?.storage.data]].map(([label, path]) => (
                      <div key={label} className="paths__row">
                        <dt>{label}</dt>
                        <dd><code>{path ?? "…"}</code>{path ? <button type="button" className="icon-button icon-button--small" aria-label={`Copy the ${label} location`} data-tip="Copy" onClick={() => void copy(path)}><Icon name="copy" size={14} /></button> : null}</dd>
                      </div>
                    ))}
                  </dl>
                ) : null}
              </div>
              <BackupPanel />
              <Row label="License and source" help="GNU AGPL version 3 only. Provided without warranty.">
                <a className="link-button" href="https://github.com/Rakshak-D/rag-pdf#license" target="_blank" rel="noreferrer">Get source and notices ↗</a>
              </Row>
              {status?.research_enabled ? <p className="setting__note">Research APIs are on for this session (started with <code>--research</code>).</p> : null}
            </section>
          </div>
        </div>
      </div>

    </div>
  );
}
