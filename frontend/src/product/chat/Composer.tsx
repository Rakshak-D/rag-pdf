import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { api } from "../api/client";
import type { Asked, LibraryDocument, ThinkingChoice } from "../api/types";
import { EvidenceList, FigureCrop } from "../collect/Evidence";
import { asAsked, itemsOf } from "../collect/store";
import { useAppData } from "../AppData";
import { documentState, errorText, formatBytes } from "../format";
import { Icon } from "../ui/Icon";
import { Menu, type MenuItem } from "../ui/Menu";
import { useVision } from "../viewer/useVision";

interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onStop: () => void;
  answering: boolean;
  documents: LibraryDocument[];
  uploading: number;
  onRemoveDocument: (id: string) => void;
  onFiles: (files: File[]) => void;
  onPickFromLibrary: () => void;
  blockedReason: string | null;
  setupVisible?: boolean;
  autoFocus?: boolean | undefined;
  quote?: Asked | null | undefined;
  titleOf: (documentId: string) => string;
  onQuoteChange: (quote: Asked | null) => void;
  thinking: ThinkingChoice;
  onThinking: (choice: ThinkingChoice) => void;
  /** Arrow Up in an empty composer edits the last question. */
  onEditLast?: (() => void) | undefined;
  /** Hide the document chips (the reader shows its document already). */
  hideDocuments?: boolean | undefined;
  placeholder?: string | undefined;
  focusKey?: string | number | undefined;
}

const MAX_HEIGHT = 260;

/** Which model a figure goes to: it may differ from the chat model, so it is named before sending. */
function FigureReader() {
  const vision = useVision(true);
  if (!vision) return null;
  if (vision.cloud) return <> · sends this selection to {vision.model}</>;
  if (!vision.model) return <> · no installed model can see pictures</>;
  // A model is only named once it has passed the reading test; before that nobody knows which will answer.
  const proven = vision.models.some((item) => item.name === vision.model && item.reads_images === true);
  return <>{proven ? ` · ${vision.model.replace(/:latest$/, "")} looks at it` : " · the vision model is tested on first use"}</>;
}

/** The chat model, chosen where it is used. */
function ModelPicker() {
  const { status, refreshStatus, notify } = useAppData();
  const [busy, setBusy] = useState(false);
  if (status?.generation?.model) return <span className="composer__model-name">{status.generation.provider} · {status.generation.model}</span>;
  if (!status?.ollama.reachable) return null;
  const chat = status.models.filter((model) => model.capabilities.includes("completion") && !model.capabilities.includes("embedding"));
  const current = status.chat_model.name;
  if (!chat.length) return null;
  const label = current ? current.replace(/:latest$/, "") : "Choose a model";
  const items: MenuItem[] = chat.map((model) => ({
    label: model.name.replace(/:latest$/, ""),
    hint: model.parameter_size || formatBytes(model.size_bytes),
    checked: model.name === current,
    onSelect: async () => {
      if (model.name === current) return;
      setBusy(true);
      try {
        await api.updateSettings({ chat_model: model.name });
        await refreshStatus();
        notify(`Answers now use ${model.name.replace(/:latest$/, "")}.`);
      } catch (error) {
        notify(errorText(error), "error");
      } finally {
        setBusy(false);
      }
    },
  }));
  return (
    <Menu
      label="Chat model"
      heading="Chat model"
      triggerClassName="composer__model"
      trigger={<><span className={busy ? "composer__model-dot composer__model-dot--busy" : "composer__model-dot"} aria-hidden="true" />
        <span className="composer__model-name">{label}</span><Icon name="down" size={12} /></>}
      tip="Chat model"
      align="start"
      placement="above"
      items={items}
      disabled={busy}
    />
  );
}

const THINKING_LABELS: Record<ThinkingChoice, string> = {
  off: "Off", on: "On", low: "Low", medium: "Medium", high: "High", max: "Maximum",
};

/** Thinking, offered only for a model that can, with only the choices it accepts. */
function ThinkingControl({ model, value, onChange }: { model: string | null; value: ThinkingChoice; onChange: (choice: ThinkingChoice) => void }) {
  const { status } = useAppData();
  const options = status?.models.find((item) => item.name === model)?.thinking_options ?? [];
  if (options.length < 2) return null;
  const simple = options.length === 2 && options.includes("off") && options.includes("on");
  const on = value !== "off" || !options.includes("off");
  if (simple) {
    return (
      <button type="button" className={on ? "composer__think composer__think--on" : "composer__think"} aria-pressed={on} aria-label="Think"
        onClick={() => onChange(on ? "off" : "on")} data-tip={on ? "Thinks before answering: slower, often more careful" : "Think before answering"}
        data-tip-side="above"><Icon name="bulb" size={15} /><span>Think</span></button>
    );
  }
  const chosen = options.includes(value) ? value : options[0] as ThinkingChoice;
  return (
    <Menu label="Thinking" heading="Thinking" placement="above" align="start" tip="Thinking"
      triggerClassName={on ? "composer__think composer__think--on" : "composer__think"}
      trigger={<><Icon name="bulb" size={15} /><span>{chosen === "off" ? "Think" : THINKING_LABELS[chosen]}</span></>}
      items={options.map((option) => ({ label: THINKING_LABELS[option], checked: option === chosen, onSelect: () => onChange(option) }))} />
  );
}

export function Composer(props: ComposerProps) {
  const { value, onChange, onSubmit, onStop, answering, documents, uploading, onRemoveDocument, onFiles, onPickFromLibrary,
    blockedReason, quote, onQuoteChange, titleOf, onEditLast, hideDocuments } = props;
  const { status } = useAppData();
  const selections = quote ? itemsOf(quote) : [];
  const single = selections.length === 1 ? selections[0] : undefined;
  const pictures = selections.filter((item) => item.kind === "figure").length;
  // A question with pictures goes to the model that can see them, so its thinking choices apply.
  const vision = useVision(pictures > 0);
  const proven = vision?.models.find((item) => item.name === vision.model)?.reads_images === true;
  const answeringModel = pictures ? (proven ? vision?.model ?? null : null) : status?.chat_model.name ?? null;
  const input = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [sent, setSent] = useState(0);

  // Grow with the text; show a scrollbar only once the text is taller than the
  // limit (a fractional line height would otherwise leave a needless scrollbar).
  useLayoutEffect(() => {
    const element = input.current;
    if (!element) return;
    element.style.height = "0px";
    const needed = element.scrollHeight;
    element.style.height = `${Math.min(needed, MAX_HEIGHT)}px`;
    element.style.overflowY = needed > MAX_HEIGHT ? "auto" : "hidden";
  }, [value]);

  useEffect(() => { if (props.autoFocus) input.current?.focus(); }, [props.autoFocus, props.focusKey]);
  useEffect(() => { if (quote) input.current?.focus(); }, [quote]);

  const canSend = value.trim().length > 0 && !answering && blockedReason === null;
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (!canSend) return;
    setSent((count) => count + 1);
    onSubmit();
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    } else if (event.key === "Escape" && answering) {
      event.preventDefault();
      onStop();
    } else if (event.key === "ArrowUp" && !value && onEditLast && !answering) {
      event.preventDefault();
      onEditLast();
    }
  };
  const placeholder = props.placeholder ?? (quote ? quote.kind === "figure" ? "Ask about this figure"
    : quote.kind === "set" ? "Ask about these selections" : "Ask about the selected passage"
    : documents.length
      ? documents.length === 1 ? (documents[0]?.title.length ?? 0) > 25 ? "Ask about this PDF" : `Ask about “${documents[0]?.title ?? "this document"}”` : `Ask about these ${documents.length} documents`
      : "Ask anything");
  const hintId = `composer-hint-${props.focusKey ?? "main"}`;

  return (
    <form className="composer" onSubmit={submit}>
      <div className={`composer__box${answering ? " composer__box--busy" : ""}${blockedReason ? " composer__box--blocked" : ""}`}>
        {single ? (
          <div className={single.kind === "figure" ? "composer__quote composer__quote--figure" : "composer__quote"}>
            {single.kind === "figure" ? <FigureCrop quote={single} size={192} /> : <Icon name="quote" size={14} />}
            <div className="composer__quote-body">
              <span className="composer__quote-meta">{titleOf(single.document_id) ? `${titleOf(single.document_id)} · ` : ""}{single.kind === "figure" ? "figure, " : ""}page {single.page}{single.kind === "figure" ? <FigureReader /> : null}</span>
              {single.text ? <span className="composer__quote-text">{single.text}</span> : null}
            </div>
            <button type="button" className="icon-button icon-button--small" onClick={() => onQuoteChange(null)}
              aria-label={single.kind === "figure" ? "Remove the figure" : "Remove the selected passage"}>
              <Icon name="close" size={14} />
            </button>
          </div>
        ) : selections.length ? (
          <div className="composer__evidence">
            <div className="composer__evidence-head">
              <span className="composer__quote-meta">{selections.length} selections{pictures ? <FigureReader /> : null}</span>
              <button type="button" className="link-button" onClick={() => onQuoteChange(null)}>Remove all</button>
            </div>
            <EvidenceList items={selections} titleOf={titleOf}
              onRemove={(index) => onQuoteChange(asAsked(selections.filter((_item, at) => at !== index)))} />
          </div>
        ) : null}
        {!hideDocuments && (documents.length || uploading) ? (
          <ul className="composer__documents" aria-label="Documents in this conversation">
            {documents.map((doc) => {
              const state = documentState(doc);
              return (
                <li key={doc.id} className={`doc-chip doc-chip--${state.tone}`} data-tip={state.tone === "ready" ? undefined : state.detail ?? state.label}>
                  {state.tone === "working" || state.tone === "waiting" ? <span className="spinner spinner--small" aria-hidden="true" />
                    : state.tone === "ready" ? <Icon name="file" size={13} /> : <Icon name="alert" size={13} />}
                  <span className="doc-chip__title">{doc.title}</span>
                  {state.tone !== "ready" ? <span className="doc-chip__state">{state.label}</span> : null}
                  <button type="button" className="doc-chip__remove" onClick={() => onRemoveDocument(doc.id)} aria-label={`Remove ${doc.title} from this conversation`}>
                    <Icon name="close" size={11} />
                  </button>
                </li>
              );
            })}
            {uploading ? <li className="doc-chip doc-chip--working"><span className="spinner spinner--small" aria-hidden="true" /><span className="doc-chip__title">Uploading {uploading === 1 ? "1 file" : `${uploading} files`}…</span></li> : null}
          </ul>
        ) : null}
        <label className="visually-hidden" htmlFor={`composer-input-${props.focusKey ?? "main"}`}>Message</label>
        <textarea
          id={`composer-input-${props.focusKey ?? "main"}`}
          ref={input}
          rows={1}
          value={value}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={onKeyDown}
          maxLength={8000}
          aria-describedby={blockedReason ? hintId : undefined}
        />
        <div className="composer__bar">
          <Menu
            label="Add documents"
            triggerClassName="composer__tool"
            trigger={<Icon name="plus" size={17} />}
            tip="Add PDFs"
            align="start"
            placement="above"
            items={[
              { label: "Upload PDF…", icon: "upload", onSelect: () => fileInput.current?.click() },
              { label: "Choose from library…", icon: "library", onSelect: onPickFromLibrary },
            ]}
          />
          <ModelPicker />
          <ThinkingControl model={answeringModel} value={props.thinking} onChange={props.onThinking} />
          <span className="composer__spacer" />
          {answering ? (
            <button type="button" className="send-button send-button--stop" onClick={onStop} aria-label="Stop answering" data-tip="Stop (Esc)" data-tip-side="above">
              <Icon name="stop" size={12} />
            </button>
          ) : (
            <button key={sent} type="submit" className={sent ? "send-button send-button--sent" : "send-button"} disabled={!canSend}
              aria-label="Send message" data-tip="Send (Enter) · New line (Shift+Enter)" data-tip-side="above">
              <Icon name="arrowUp" size={17} />
            </button>
          )}
        </div>
        <input
          ref={fileInput}
          type="file"
          accept="application/pdf,.pdf"
          multiple
          hidden
          onChange={(event) => {
            const files = Array.from(event.target.files ?? []);
            event.target.value = "";
            if (files.length) onFiles(files);
          }}
        />
      </div>
      {blockedReason ? <p id={hintId} className={props.setupVisible ? "visually-hidden" : "composer__hint composer__hint--blocked"}><Icon name="alert" size={13} />{blockedReason}</p> : null}
    </form>
  );
}
