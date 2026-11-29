import { useEffect, useMemo, useState } from "react";
import type { LibraryDocument } from "../api/types";
import { documentState, formatDate } from "../format";
import { Dialog } from "../ui/Dialog";
import { Icon } from "../ui/Icon";

interface PickerProps {
  open: boolean;
  documents: LibraryDocument[];
  selected: string[];
  onClose: () => void;
  onConfirm: (ids: string[]) => void;
  onUpload: () => void;
}

export function LibraryPicker({ open, documents, selected, onClose, onConfirm, onUpload }: PickerProps) {
  const [chosen, setChosen] = useState<string[]>(selected);
  const [query, setQuery] = useState("");
  useEffect(() => { if (open) { setChosen(selected); setQuery(""); } }, [open, selected]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return needle ? documents.filter((doc) => `${doc.title} ${doc.filename}`.toLowerCase().includes(needle)) : documents;
  }, [documents, query]);
  const toggle = (id: string) => setChosen((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id]);

  return (
    <Dialog
      open={open}
      title="Choose documents"
      size="large"
      onClose={onClose}
      actions={<>
        <button type="button" className="button button--ghost" onClick={onUpload}><Icon name="upload" size={16} />Upload PDF</button>
        <span className="dialog__spacer" />
        <button type="button" className="button button--ghost" onClick={onClose}>Cancel</button>
        <button type="button" className="button button--primary" onClick={() => onConfirm(chosen)}>
          {chosen.length ? `Use ${chosen.length} ${chosen.length === 1 ? "document" : "documents"}` : "Use no documents"}
        </button>
      </>}
    >
      {documents.length ? (
        <>
          <label className="search-field">
            <Icon name="search" size={16} />
            <span className="visually-hidden">Search documents</span>
            <input type="search" value={query} placeholder="Search your library" onChange={(event) => setQuery(event.target.value)} autoFocus />
          </label>
          <ul className="picker" aria-label="Library documents">
            {filtered.map((doc) => {
              const state = documentState(doc);
              const checked = chosen.includes(doc.id);
              return (
                <li key={doc.id}>
                  <label className={checked ? "picker__row picker__row--checked" : "picker__row"}>
                    <input type="checkbox" checked={checked} onChange={() => toggle(doc.id)} />
                    <span className="picker__main">
                      <span className="picker__title">{doc.title}</span>
                      <span className="picker__meta">
                        {doc.page_count ? `${doc.page_count} pages · ` : ""}{formatDate(doc.created_at)}
                        {state.tone !== "ready" ? <span className={`status-text status-text--${state.tone}`}> · {state.label}</span> : null}
                      </span>
                    </span>
                  </label>
                </li>
              );
            })}
            {!filtered.length ? <li className="picker__empty">No documents match “{query}”.</li> : null}
          </ul>
        </>
      ) : (
        <p className="dialog__text">Your library is empty. Upload a PDF to ask questions about it.</p>
      )}
    </Dialog>
  );
}
