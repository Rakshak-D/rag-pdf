import { useEffect, useRef, type FormEvent, type KeyboardEvent } from "react";
import type { LibraryDocument } from "../api/types";
import { documentState } from "../format";
import { Icon } from "../ui/Icon";
import { Menu } from "../ui/Menu";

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
  autoFocus?: boolean;
}

export function Composer(props: ComposerProps) {
  const { value, onChange, onSubmit, onStop, answering, documents, uploading, onRemoveDocument, onFiles, onPickFromLibrary, blockedReason } = props;
  const input = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const element = input.current;
    if (!element) return;
    element.style.height = "auto";
    element.style.height = `${Math.min(element.scrollHeight, 240)}px`;
  }, [value]);

  useEffect(() => { if (props.autoFocus) input.current?.focus(); }, [props.autoFocus]);

  const canSend = value.trim().length > 0 && !answering && blockedReason === null;
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (canSend) onSubmit();
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };
  const placeholder = documents.length
    ? documents.length === 1 ? `Ask about “${documents[0]?.title ?? "this document"}”` : `Ask about these ${documents.length} documents`
    : "Ask anything, or attach a PDF";

  return (
    <form className="composer" onSubmit={submit}>
      {documents.length || uploading ? (
        <ul className="composer__documents" aria-label="Documents in this conversation">
          {documents.map((doc) => {
            const state = documentState(doc);
            return (
              <li key={doc.id} className={`doc-chip doc-chip--${state.tone}`} title={state.detail ?? state.label}>
                {state.tone === "working" || state.tone === "waiting" ? <span className="spinner spinner--small" aria-hidden="true" />
                  : state.tone === "ready" ? <Icon name="file" size={14} /> : <Icon name="alert" size={14} />}
                <span className="doc-chip__title">{doc.title}</span>
                {state.tone !== "ready" ? <span className="doc-chip__state">{state.label}</span> : null}
                <button type="button" className="doc-chip__remove" onClick={() => onRemoveDocument(doc.id)} aria-label={`Remove ${doc.title} from this conversation`}>
                  <Icon name="close" size={12} />
                </button>
              </li>
            );
          })}
          {uploading ? <li className="doc-chip doc-chip--working"><span className="spinner spinner--small" aria-hidden="true" /><span className="doc-chip__title">Uploading {uploading === 1 ? "1 file" : `${uploading} files`}…</span></li> : null}
        </ul>
      ) : null}
      <div className="composer__box">
        <Menu
          label="Attach documents"
          triggerClassName="icon-button composer__attach"
          trigger={<><Icon name="paperclip" /><span className="visually-hidden">Attach documents</span></>}
          align="start"
          placement="above"
          items={[
            { label: "Upload PDF…", icon: "upload", onSelect: () => fileInput.current?.click() },
            { label: "Choose from library…", icon: "library", onSelect: onPickFromLibrary },
          ]}
        />
        <label className="visually-hidden" htmlFor="composer-input">Message</label>
        <textarea
          id="composer-input"
          ref={input}
          rows={1}
          value={value}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={onKeyDown}
          maxLength={8000}
        />
        {answering ? (
          <button type="button" className="send-button send-button--stop" onClick={onStop} aria-label="Stop answering"><Icon name="stop" /></button>
        ) : (
          <button type="submit" className="send-button" disabled={!canSend} aria-label="Send message"><Icon name="send" /></button>
        )}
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
      <p className={blockedReason ? "composer__hint composer__hint--blocked" : documents.length ? "composer__hint" : "composer__hint composer__hint--tip"}>
        {blockedReason ?? (documents.length ? "Answers come only from the attached documents, with citations." : "Enter to send · Shift + Enter for a new line")}
      </p>
    </form>
  );
}
