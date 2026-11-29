import { useMemo, useRef, useState, type DragEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { LibraryDocument } from "../api/types";
import { useAppData } from "../AppData";
import { documentState, errorText, formatBytes, formatDate } from "../format";
import { Confirm, Dialog } from "../ui/Dialog";
import { Icon } from "../ui/Icon";
import { Menu } from "../ui/Menu";

export function LibraryScreen() {
  const { documents, documentsLoaded, uploads, uploadFiles, refreshDocuments, notify } = useAppData();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [dragging, setDragging] = useState(false);
  const [renaming, setRenaming] = useState<{ doc: LibraryDocument; title: string } | null>(null);
  const [removing, setRemoving] = useState<LibraryDocument | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return needle ? documents.filter((doc) => `${doc.title} ${doc.filename}`.toLowerCase().includes(needle)) : documents;
  }, [documents, query]);
  const selectedReady = selected.filter((id) => documents.some((doc) => doc.id === id));

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    dragDepth.current = 0;
    setDragging(false);
    const files = Array.from(event.dataTransfer.files);
    if (files.length) void uploadFiles(files);
  };

  const act = async (action: () => Promise<unknown>, success?: string) => {
    try {
      await action();
      if (success) notify(success);
    } catch (error) {
      notify(errorText(error), "error");
    } finally {
      void refreshDocuments();
    }
  };

  const ask = (ids: string[]) => navigate("/", { state: { attach: ids } });

  return (
    <div
      className={dragging ? "library library--dragging" : "library"}
      onDragEnter={(event) => { if (event.dataTransfer.types.includes("Files")) { dragDepth.current += 1; setDragging(true); } }}
      onDragLeave={() => { dragDepth.current = Math.max(0, dragDepth.current - 1); if (!dragDepth.current) setDragging(false); }}
      onDragOver={(event) => { if (event.dataTransfer.types.includes("Files")) event.preventDefault(); }}
      onDrop={onDrop}
    >
      <header className="screen-header">
        <h1 className="screen-header__title">Library</h1>
        <div className="screen-header__actions">
          {selectedReady.length ? (
            <>
              <button type="button" className="button button--ghost" onClick={() => setSelected([])}>Clear selection</button>
              <button type="button" className="button" onClick={() => ask(selectedReady)}>
                <Icon name="chat" size={16} />Ask about {selectedReady.length === 1 ? "1 document" : `${selectedReady.length} documents`}
              </button>
            </>
          ) : null}
          <button type="button" className="button button--primary" onClick={() => fileInput.current?.click()}>
            <Icon name="upload" size={16} />Upload PDFs
          </button>
        </div>
        <input ref={fileInput} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(event) => {
          const files = Array.from(event.target.files ?? []);
          event.target.value = "";
          if (files.length) void uploadFiles(files);
        }} />
      </header>

      <div className="library__body">
        {!documentsLoaded ? <div className="library__state" role="status"><span className="spinner" aria-hidden="true" />Loading your library…</div> : null}

        {documentsLoaded && !documents.length && !uploads.length ? (
          <button type="button" className="dropzone" onClick={() => fileInput.current?.click()}>
            <Icon name="upload" size={28} />
            <strong>Add your first PDF</strong>
            <span>Drop PDF files here or click to choose. They are prepared for search automatically and never leave this computer.</span>
          </button>
        ) : null}

        {documents.length || uploads.length ? (
          <>
            <div className="library__toolbar">
              <label className="search-field">
                <Icon name="search" size={16} />
                <span className="visually-hidden">Search documents</span>
                <input type="search" value={query} placeholder="Search by title or file name" onChange={(event) => setQuery(event.target.value)} />
              </label>
              <span className="library__count">{documents.length} {documents.length === 1 ? "document" : "documents"}</span>
            </div>
            <ul className="doc-list" aria-label="Documents">
              {uploads.map((upload) => (
                <li key={upload.key} className="doc-row doc-row--pending">
                  <span className="doc-row__check" />
                  <Icon name="file" size={20} className="doc-row__icon" />
                  <div className="doc-row__main"><span className="doc-row__title">{upload.name}</span><span className="doc-row__meta">Uploading…</span></div>
                  <span className="status status--working"><span className="spinner spinner--small" aria-hidden="true" />Uploading</span>
                  <span />
                </li>
              ))}
              {filtered.map((doc) => {
                const state = documentState(doc);
                const checked = selected.includes(doc.id);
                const working = doc.status === "queued" || doc.status === "processing";
                return (
                  <li key={doc.id} className={checked ? "doc-row doc-row--selected" : "doc-row"}>
                    <input
                      type="checkbox"
                      className="doc-row__check"
                      checked={checked}
                      aria-label={`Select ${doc.title}`}
                      onChange={() => setSelected((current) => current.includes(doc.id) ? current.filter((id) => id !== doc.id) : [...current, doc.id])}
                    />
                    <Icon name="file" size={20} className="doc-row__icon" />
                    <div className="doc-row__main">
                      <Link className="doc-row__title" to={`/documents/${doc.id}`}>{doc.title}</Link>
                      <span className="doc-row__meta">
                        {[doc.page_count ? `${doc.page_count} ${doc.page_count === 1 ? "page" : "pages"}` : null, formatBytes(doc.size_bytes), `Added ${formatDate(doc.created_at)}`]
                          .filter(Boolean).join(" · ")}
                      </span>
                      {state.detail && state.tone !== "working" ? <span className={`doc-row__detail status-text--${state.tone}`}>{state.detail}</span> : null}
                    </div>
                    <span className={`status status--${state.tone}`}>
                      {state.tone === "working" || state.tone === "waiting" ? <span className="spinner spinner--small" aria-hidden="true" /> : null}
                      {state.label}
                      {state.tone === "working" && state.progress !== undefined ? (
                        <span className="progress progress--inline" aria-hidden="true"><span style={{ width: `${Math.round(state.progress * 100)}%` }} /></span>
                      ) : null}
                    </span>
                    <Menu label={`Options for ${doc.title}`} items={[
                      { label: "Ask about this document", icon: "chat", onSelect: () => ask([doc.id]) },
                      { label: "Open", icon: "book", onSelect: () => navigate(`/documents/${doc.id}`) },
                      { label: "Rename", icon: "pencil", onSelect: () => setRenaming({ doc, title: doc.title }) },
                      ...(doc.status === "failed" || doc.status === "cancelled" || (doc.status === "queued" && doc.error_code)
                        ? [{ label: "Try again", icon: "refresh" as const, onSelect: () => void act(() => api.retryDocument(doc.id)) }] : []),
                      ...(working ? [{ label: "Stop preparing", icon: "stop" as const, onSelect: () => void act(() => api.cancelDocument(doc.id)) }] : []),
                      { label: "Remove from library", icon: "trash", danger: true, onSelect: () => setRemoving(doc) },
                    ]} />
                  </li>
                );
              })}
              {documents.length && !filtered.length ? <li className="doc-list__empty">No documents match “{query}”.</li> : null}
            </ul>
            <p className="library__hint">Drop PDF files anywhere on this page to add them.</p>
          </>
        ) : null}
      </div>

      {dragging ? <div className="library__drop" aria-hidden="true"><Icon name="upload" size={32} /><span>Drop to add to your library</span></div> : null}

      <Dialog
        open={renaming !== null}
        title="Rename document"
        onClose={() => setRenaming(null)}
        actions={<>
          <button type="button" className="button button--ghost" onClick={() => setRenaming(null)}>Cancel</button>
          <button type="submit" form="rename-document" className="button button--primary">Save</button>
        </>}
      >
        <form id="rename-document" onSubmit={(event) => {
          event.preventDefault();
          if (!renaming?.title.trim()) return;
          const { doc, title } = renaming;
          setRenaming(null);
          void act(() => api.renameDocument(doc.id, title.trim()));
        }}>
          <label className="field">
            <span className="field__label">Title</span>
            <input value={renaming?.title ?? ""} maxLength={200} autoFocus onChange={(event) => setRenaming((current) => current && { ...current, title: event.target.value })} />
          </label>
          <p className="field__help">The file name ({renaming?.doc.filename}) is kept.</p>
        </form>
      </Dialog>

      <Confirm
        open={removing !== null}
        title="Remove this document?"
        body={<p className="dialog__text">“{removing?.title}” and its search index will be deleted from this computer. Conversations keep their text, but its citations can no longer open the page.</p>}
        confirmLabel="Remove"
        danger
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          const doc = removing;
          setRemoving(null);
          if (doc) {
            setSelected((current) => current.filter((id) => id !== doc.id));
            void act(() => api.deleteDocument(doc.id), `Removed “${doc.title}”.`);
          }
        }}
      />
    </div>
  );
}
