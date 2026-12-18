import { useCallback, useEffect, useState, type CSSProperties, type ReactNode } from "react";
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

function Row({ label, help, htmlFor, children, id }: { label: string; help?: string; htmlFor?: string; children: ReactNode; id?: string }) {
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

function GenerationForm({ current }: { current: Generation }) {
  const { refreshStatus, notify, status } = useAppData();
  const [provider, setProvider] = useState(current.provider);
  const [model, setModel] = useState(current.model);
  const [secret, setSecret] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const saved = provider === current.provider && current.has_key;
  const local = provider === "Ollama";

  async function submit(discover: boolean) {
    setBusy(true);
    try {
      const credentials = { provider, key: secret.trim() };
      if (discover) {
        const ids = await api.discover(credentials);
        setModels(ids);
        notify(ids.length ? "Model list refreshed. Access depends on your account." : "No models listed. Enter an ID manually.");
      } else {
        await api.generation({ ...credentials, model: model.trim() });
        setSecret("");
        await refreshStatus();
        notify(local ? "Cloud key removed." : "Saved. No test request sent.");
      }
    } catch (error) {
      notify(errorText(error), "error");
    } finally {
      setBusy(false);
    }
  }

  return <>
    <Row label="Answer provider" id="provider-label" help={provider !== current.provider ? `Currently using ${current.provider}.` : ""}>
      <Select label="Answer provider" labelledBy="provider-label" value={provider} disabled={busy}
        options={["Ollama", ...current.providers].map(value => ({ value, label: value }))}
        onChange={value => {
          setProvider(value);
          setSecret("");
          setModels([]);
          setModel(value === current.provider ? current.model : "");
        }} />
    </Row>
    {!local && <>
      <Row label="API key" htmlFor="generation-key"
        help={current.persistent ? "Protected by your Windows account. Switching providers replaces the saved key." : "Kept until the engine stops."}>
        <span className="inline-form">
          <input id="generation-key" type="password" autoComplete="off" disabled={busy} value={secret}
            placeholder={saved ? "Replace saved key" : "Enter key"} onChange={event => { setSecret(event.target.value); setModels([]); }} />
          <button className="button" disabled={busy || (!saved && !secret.trim())} onClick={() => void submit(true)}>
            {models.length ? "Refresh" : "List models"}
          </button>
        </span>
      </Row>
      <Row label="Model ID" htmlFor="generation-model" help="Enter an ID or choose a listed model that supports chat. Listing models sends only your key.">
        <span className="inline-form">
          <input id="generation-model" list="provider-models" disabled={busy} value={model} spellCheck={false}
            autoCapitalize="off" onChange={event => setModel(event.target.value)} />
          <datalist id="provider-models">{models.map(id => <option key={id} value={id} />)}</datalist>
        </span>
      </Row>
      {!status?.ollama.reachable && !status?.keyword_only &&
        <p className="setting__note"><a href="#settings-search">Use keyword search</a> to index documents without Ollama.</p>}
    </>}
    {(!local || current.provider !== "Ollama") &&
      <Row label={local ? "Remove cloud access" : "Cloud requests"}
        help={local ? "Return to your local model selection." :
          `${provider} receives questions, chat history and relevant text, including selected passages and notes. Study and Compare can make multiple paid requests. Images stay local.`}>
        <button className="button button--primary" disabled={busy || (!local && (!model.trim() || (!saved && !secret.trim())))}
          onClick={() => void submit(false)}>{local ? "Remove key and use Ollama" : "Save provider"}</button>
      </Row>}
  </>;
}


export function SettingsScreen() {
  const { status, refreshStatus, documents, notify } = useAppData();
  const [settings, setSettings] = useState<Settings | null>(null);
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
  const refreshVision = useCallback(() => { api.vision().then(setVision).catch(() => setVision(null)); }, []);
  const { pull, start, cancel } = useModelPull(useCallback(() => { void refreshStatus(); }, [refreshStatus]));

  const refreshProgress = useCallback(() => { void refreshStatus(); }, [refreshStatus]);

  useEffect(() => {
    api.settings().then(setSettings).catch((error: unknown) => notify(errorText(error), "error"));
    void refreshStatus();
    refreshVision();
  }, [notify, refreshStatus, refreshVision]);

  const save = async (changes: Partial<Settings>) => {
    if (changes.keyword_only !== undefined) {
      setSettings(current => current ? { ...current, ...changes } : current);
    }
    try {
      setSettings(await api.updateSettings(changes));
      void refreshStatus();
      refreshVision();
      notify("Saved.");
    } catch (error) {
      if (changes.keyword_only !== undefined) setSettings(settings);
      notify(errorText(error), "error");
    }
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
              <div className={`connection connection--${status === null ? "unknown" : status.ollama.reachable ? "ok" : "error"}`} role="status">
                <span className="connection__dot" aria-hidden="true" />
                <span className="connection__text">{status === null ? "Checking Ollama…"
                  : status.runtime === "starting" ? "Starting Ollama…"
                  : status.runtime === "unhealthy" ? "Ollama is not responding."
                  : status.ollama.reachable ? `Ollama ${status.ollama.version ?? ""} is running`
                    : "Ollama isn’t running. Local models are unavailable."}</span>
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
              <Row label="Figure model" help="Looks at pictures you select in a PDF. Each model is first tested on a small image." id="vision-model-label">
                <Select label="Figure model" labelledBy="vision-model-label" value={settings?.vision_model ?? ""} disabled={offline}
                  options={visionOptions(vision, settings?.vision_model ?? null)}
                  onChange={(value) => void save({ vision_model: value || null })} />
              </Row>
              {vision && !vision.models.length ? (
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

            <SearchSection status={status} settings={settings} indexed={indexed} disabled={offline}
              onSave={(changes) => void save(changes)} onRefresh={refreshProgress} />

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
              <Row label="On this computer" help="Documents, conversations, notes and indexes never leave it.">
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
              {status?.research_enabled ? <p className="setting__note">Research APIs are on for this session (started with <code>--research</code>).</p> : null}
            </section>
          </div>
        </div>
      </div>

    </div>
  );
}
