import { useEffect, useState } from "react";
import type { AppStatus, Retrieval, RetrievalMode, SearchModel, Settings } from "../api/types";
import { formatBytes } from "../format";
import { Confirm } from "../ui/Dialog";
import { Select, type SelectOption } from "../ui/Select";

const MODES: Array<{ value: RetrievalMode; label: string; help: string }> = [
  { value: "unified", label: "One model", help: "One multimodal model searches both words and pictures." },
  { value: "specialized", label: "Two models", help: "One model for words, another for pictures." },
  { value: "text", label: "Text only", help: "Pictures are found by their captions, not by what they show." },
];
const PROGRESS_MS = 2500;

export function shortName(name: string): string {
  if (name.startsWith("onnx:")) return name.slice(5);
  if (name.startsWith("cloud:")) return name.slice(6);
  if (name === "research:bge-large-en-v1.5") return "BGE Large";
  if (name === "research:openclip-vit-l-14") return "OpenCLIP ViT-L/14";
  return name.replace(/:latest$/, "");
}

function options(models: SearchModel[], configured: string | null, automatic: string | null): Array<SelectOption<string>> {
  const list: Array<SelectOption<string>> = [];
  if (automatic !== null) list.push({ value: "", label: automatic ? `Automatic (${shortName(automatic)})` : "Automatic" });
  for (const model of models) {
    list.push({ value: model.name, label: shortName(model.name),
      hint: model.experimental ? "Experimental" : model.parameter_size || formatBytes(model.size_bytes) });
  }
  if (configured && !models.some((model) => model.name === configured)) list.push({ value: configured, label: `${shortName(configured)} (not installed)` });
  return list;
}

/** What search can do right now, in one line, and what is still being built. */
export function describe(retrieval: Retrieval, textModel: string | null): string {
  const { figures } = retrieval;
  const pictures = (count: number) => `${count} ${count === 1 ? "picture" : "pictures"}`;
  if (retrieval.problem) {
    return `${retrieval.problem}${retrieval.active_text_model ? " The index in use stays as it is." : ""}`;
  }
  const textPending = textModel && retrieval.active_text_model && textModel !== retrieval.active_text_model;
  if (textPending || retrieval.switching) {
    const progress = retrieval.visual_model && figures.indexed < figures.total ? ` Pictures: ${figures.indexed} of ${figures.total}.` : "";
    return `Building the new index; search keeps using the current one until it is complete.${progress}`;
  }
  if (!retrieval.visual_model) return "Pictures are found by their captions, and only when you ask for them.";
  if (figures.documents_pending > 0) {
    return `Indexing pictures: ${figures.indexed} of ${pictures(figures.total)} so far, ${figures.documents_pending} `
      + `${figures.documents_pending === 1 ? "document" : "documents"} to go. Text search works meanwhile.`;
  }
  if (!retrieval.pixel_search) return "Picture search is being prepared.";
  const unread = figures.failed ? ` ${pictures(figures.failed)} could not be read.` : "";
  const asked = retrieval.unasked_pictures ? "" : " This model has no measured threshold, so pictures appear only when you ask.";
  return `Pictures are found by what they show: ${figures.indexed} of ${pictures(figures.total)} indexed.${unread}${asked}`;
}

interface Props {
  children?: React.ReactNode;
  status: AppStatus | null;
  settings: Settings | null;
  /** Documents that would be re-indexed by a change of passage model. */
  indexed: number;
  disabled: boolean;
  onSave: (changes: Partial<Settings>) => void;
  onRefresh: () => void;
}

export function SearchSection({ status, settings, indexed, disabled, onSave, onRefresh, children }: Props) {
  const [pending, setPending] = useState<Partial<Settings> | null>(null);
  const models = status?.search_models ?? [];
  const retrieval = status?.retrieval ?? null;
  const textModels = models.filter((model) => model.text && (!model.name.startsWith("cloud:") || model.name === settings?.embedding_model));
  const pictureModels = models.filter((model) => model.pictures);
  const multimodal = models.filter((model) => model.multimodal);
  const mode: RetrievalMode = settings?.retrieval_mode ?? retrieval?.mode ?? "text";
  const textName = settings?.embedding_model ?? null;
  // Also while the picture index in use is not yet the chosen one (including the moment after turning it off).
  const building = retrieval !== null && !retrieval.problem && (retrieval.switching || retrieval.figures.documents_pending > 0
    || retrieval.visual_model !== retrieval.active_visual_model
    || Boolean(textName && retrieval.active_text_model && textName !== retrieval.active_text_model));

  // Progress is followed only while something is being built.
  useEffect(() => {
    if (!building) return undefined;
    const timer = window.setInterval(() => { if (!document.hidden) onRefresh(); }, PROGRESS_MS);
    return () => window.clearInterval(timer);
  }, [building, onRefresh]);

  /** A new passage model re-indexes every document, so it is confirmed first. */
  const change = (changes: Partial<Settings>) => {
    const next = changes.embedding_model;
    const current = textName ?? status?.embedding_model.name ?? null;
    if (next !== undefined && next !== null && next !== current && indexed > 0) setPending(changes);
    else onSave(changes);
  };

  const chooseMode = (value: RetrievalMode) => {
    if (value === "unified") {
      const keep = multimodal.find((model) => model.name === (textName ?? status?.embedding_model.name));
      const pick = keep ?? multimodal.find((model) => !model.experimental) ?? multimodal[0];
      if (pick) change({ retrieval_mode: "unified", embedding_model: pick.name });
    } else if (value === "specialized") {
      const pick = pictureModels.find((model) => model.name === (settings?.visual_model ?? retrieval?.visual_model))
        ?? pictureModels.find((model) => !model.experimental) ?? pictureModels[0];
      if (pick) change({ retrieval_mode: "specialized", visual_model: pick.name });
    } else {
      change({ retrieval_mode: "text" });
    }
  };

  const unavailable = (value: RetrievalMode) => (value === "unified" && !multimodal.length) || (value === "specialized" && !pictureModels.length);
  const experimental = [textName, mode === "specialized" ? settings?.visual_model ?? null : null]
    .some((name) => models.some((model) => model.name === name && model.experimental));

  return (
    <section className="settings-section" id="settings-search" aria-labelledby="search-heading">
      <h2 id="search-heading">Search</h2>
      {children}
      {settings?.keyword_only !== undefined && <label className="setting">
        <span className="setting__text">
          <span className="setting__label">Keyword search only</span>
          <span className="setting__help">Match words in passages and captions without running a model. Existing vectors are kept.</span>
        </span>
        <span className="setting__control"><input type="checkbox" checked={settings.keyword_only}
          onChange={event => onSave({ keyword_only: event.target.checked })} /></span>
      </label>}
      {!settings?.keyword_only && <>
      <div className="setting">
        <div className="setting__text">
          <span className="setting__label" id="method-label">Method</span>
          <span className="setting__help">{MODES.find((item) => item.value === mode)?.help}
            {settings && (settings.retrieval_mode
              ? <> <button type="button" className="link-button" disabled={disabled}
                onClick={() => onSave({ retrieval_mode: null })}>Use Automatic</button></>
              : " Chosen automatically.")}</span>
        </div>
        <div className="setting__control">
          <div className="segmented" role="radiogroup" aria-labelledby="method-label">
            {MODES.map((item) => (
              <label key={item.value} className={mode === item.value ? "segmented__option segmented__option--on" : "segmented__option"}
                data-tip={unavailable(item.value) ? "Needs a model that can embed pictures, such as embeddinggemma-2:740m" : undefined}>
                <input type="radio" name="retrieval-mode" value={item.value} checked={mode === item.value}
                  disabled={disabled || unavailable(item.value)} onChange={() => chooseMode(item.value)} />
                <span>{item.label}</span>
              </label>
            ))}
          </div>
        </div>
      </div>
      <div className="setting">
        <div className="setting__text">
          <span className="setting__label" id="embedding-model-label">{mode === "specialized" ? "Text model" : "Search model"}</span>
        </div>
        <div className="setting__control">
          <Select label={mode === "specialized" ? "Text model" : "Search model"} labelledBy="embedding-model-label" value={textName ?? ""} disabled={disabled}
            options={options(mode === "unified" ? multimodal : textModels, textName,
              mode === "unified" || textName ? null : status?.embedding_model.name ?? "")}
            onChange={(value) => { if (value !== (textName ?? "")) change({ embedding_model: value || null }); }} />
        </div>
      </div>
      {mode === "specialized" ? (
        <div className="setting">
          <div className="setting__text"><span className="setting__label" id="visual-model-label">Picture model</span></div>
          <div className="setting__control">
            <Select label="Picture model" labelledBy="visual-model-label" value={settings?.visual_model ?? retrieval?.visual_model ?? ""}
              disabled={disabled} options={options(pictureModels, settings?.visual_model ?? null, null)}
              onChange={(value) => change({ retrieval_mode: "specialized", visual_model: value || null })} />
          </div>
        </div>
      ) : null}
      {retrieval ? (
        <p className={retrieval.problem ? "setting__note setting__note--problem" : "setting__note"} role="status">
          {describe(retrieval, textName)}
          {retrieval.problem ? <> <button type="button" className="link-button" onClick={() => onSave({ retrieval_mode: settings?.retrieval_mode ?? null })}>Try again</button></> : null}
        </p>
      ) : null}
      {experimental ? (
        <p className="setting__note">The research models are experimental here. They run in the research environment, take about
          2 GB of graphics memory each, and need several seconds to load after a pause.</p>
      ) : null}
      <Confirm
        open={pending !== null}
        title="Change the search model?"
        body={<p className="dialog__text">{`All ${indexed} indexed ${indexed === 1 ? "document is" : "documents are"} re-indexed with the new model in the background. Search keeps using the current index until the new one is complete.`}</p>}
        confirmLabel="Change and re-index"
        onCancel={() => setPending(null)}
        onConfirm={() => { const changes = pending; setPending(null); if (changes) onSave(changes); }}
      />
      </>}
    </section>
  );
}
