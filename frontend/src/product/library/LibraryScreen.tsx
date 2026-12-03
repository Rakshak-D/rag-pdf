import { useMemo, useRef, useState, type DragEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { LibraryDocument } from "../api/types";
import { useAppData } from "../AppData";
import { documentState, errorText, formatBytes, formatDate } from "../format";
import { Confirm, Dialog } from "../ui/Dialog";
import { Cover } from "../ui/Cover";
import { Icon } from "../ui/Icon";
import { Menu, type MenuItem } from "../ui/Menu";
import { Header } from "../ui/Header";
import { Select } from "../ui/Select";

const VIEW_KEY = "rag-pdf.library.view";
const SORT_KEY = "rag-pdf.library.sort";
type Sort = "recent" | "title" | "pages";
const SORTS: Array<{ value: Sort; label: string }> = [{ value: "recent", label: "Recently added" }, { value: "title", label: "Title" }, { value: "pages", label: "Length" }];
function storedSort(): Sort {
  try { const value = window.localStorage.getItem(SORT_KEY); return value === "title" || value === "pages" ? value : "recent"; } catch { return "recent"; }
}
function storedView(): "grid" | "list" {
  try { return window.localStorage.getItem(VIEW_KEY) === "list" ? "list" : "grid"; } catch { return "grid"; }
}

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
  const [view, setViewState] = useState<"grid" | "list">(storedView);
  const [sort, setSortState] = useState<Sort>(storedSort);
  const setSort = (value: Sort) => {
    setSortState(value);
    try { window.localStorage.setItem(SORT_KEY, value); } catch { /* a preference only */ }
  };
  const setView = (value: "grid" | "list") => {
    setViewState(value);
    try { window.localStorage.setItem(VIEW_KEY, value); } catch { /* a preference only */ }
  };

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const shown = needle ? documents.filter((doc) => `${doc.title} ${doc.filename}`.toLowerCase().includes(needle)) : [...documents];
    if (sort === "title") shown.sort((a, b) => a.title.localeCompare(b.title));
    else if (sort === "pages") shown.sort((a, b) => (b.page_count ?? 0) - (a.page_count ?? 0));
    else shown.sort((a, b) => b.created_at - a.created_at);
    return shown;
  }, [documents, query, sort]);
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

  const ask = (ids: string[]) => navigate("/", { state: { attach: ids, fresh: Date.now() } });
  const options = (doc: LibraryDocument): MenuItem[] => {
    const working = doc.status === "queued" || doc.status === "processing";
    return [
      { label: "Ask about this document", icon: "chat", onSelect: () => ask([doc.id]) },
      { label: "Open", icon: "book", onSelect: () => navigate(`/documents/${doc.id}`) },
      { label: "Rename", icon: "pencil", onSelect: () => setRenaming({ doc, title: doc.title }) },
      ...(doc.status === "failed" || doc.status === "cancelled" || (doc.status === "queued" && doc.error_code)
        ? [{ label: "Try again", icon: "refresh" as const, onSelect: () => void act(() => api.retryDocument(doc.id)) }] : []),
      ...(working ? [{ label: "Stop preparing", icon: "stop" as const, onSelect: () => void act(() => api.cancelDocument(doc.id)) }] : []),
      { label: "Remove from library", icon: "trash", danger: true, onSelect: () => setRemoving(doc) },
    ];
  };
  const preparing = documents.filter((doc) => doc.status === "queued" || doc.status === "processing").length;
  const pages = documents.reduce((sum, doc) => sum + (doc.page_count ?? 0), 0);
  const libraryMeta = documents.length
    ? `${documents.length} ${documents.length === 1 ? "document" : "documents"} · ${pages.toLocaleString()} pages${preparing ? ` · ${preparing} preparing` : ""}`
    : null;
  const toggle = (id: string) => setSelected((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id]);

  return (
    <div
      className={dragging ? "screen library library--dragging" : "screen library"}
      onDragEnter={(event) => { if (event.dataTransfer.types.includes("Files")) { dragDepth.current += 1; setDragging(true); } }}
      onDragLeave={() => { dragDepth.current = Math.max(0, dragDepth.current - 1); if (!dragDepth.current) setDragging(false); }}
      onDragOver={(event) => { if (event.dataTransfer.types.includes("Files")) event.preventDefault(); }}
      onDrop={onDrop}
    >
      <Header
        title="Library"
        meta={documentsLoaded ? libraryMeta : null}
        actions={<>
          {documents.length ? (
            <>
              <label className="search-field head__search">
                <Icon name="search" size={15} />
                <span className="visually-hidden">Search documents</span>
                <input type="search" value={query} placeholder="Filter by title" onChange={(event) => setQuery(event.target.value)} />
              </label>
              <Select label="Sort documents" value={sort} options={SORTS} onChange={setSort} className="select--quiet" />
              <div className="toggle" role="group" aria-label="View">
                <button type="button" className={view === "grid" ? "toggle__item toggle__item--on" : "toggle__item"} aria-pressed={view === "grid"}
                  onClick={() => setView("grid")} aria-label="Grid view" data-tip="Covers"><Icon name="grid" size={15} /></button>
                <button type="button" className={view === "list" ? "toggle__item toggle__item--on" : "toggle__item"} aria-pressed={view === "list"}
                  onClick={() => setView("list")} aria-label="List view" data-tip="List"><Icon name="list" size={15} /></button>
              </div>
            </>
          ) : null}
          <button type="button" className="button button--primary" onClick={() => fileInput.current?.click()}>
            <Icon name="upload" size={15} />Upload PDFs
          </button>
        </>}
      />
      <input ref={fileInput} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(event) => {
        const files = Array.from(event.target.files ?? []);
        event.target.value = "";
        if (files.length) void uploadFiles(files);
      }} />
      {selectedReady.length ? (
        <div className="selection-strip" role="region" aria-label="Selected documents">
          <span>{selectedReady.length} selected</span>
          <button type="button" className="button button--small button--primary" onClick={() => ask(selectedReady)}>
            <Icon name="chat" size={15} />Ask about {selectedReady.length === 1 ? "1 document" : `${selectedReady.length} documents`}
          </button>
          <button type="button" className="button button--small button--ghost" onClick={() => setSelected([])}>Clear</button>
        </div>
      ) : null}

      <div className="screen__body library__body">
        {!documentsLoaded ? <div className="library__state" role="status"><span className="spinner" aria-hidden="true" />Loading your library…</div> : null}

        {documentsLoaded && !documents.length && !uploads.length ? (
          <button type="button" className="dropzone" onClick={() => fileInput.current?.click()}>
            <span className="dropzone__art" aria-hidden="true"><i /><i /><i /></span>
            <strong>Add your first PDF</strong>
            <span>Drop files anywhere here, or browse. Each one is read and indexed on this computer.</span>
          </button>
        ) : null}

        {documents.length || uploads.length ? (
          <>
            {view === "grid" ? (
              <ul className="doc-grid" aria-label="Documents">
                {uploads.map((upload) => (
                  <li key={upload.key} className="doc-card doc-card--pending">
                    <span className="cover cover--medium cover--working" aria-hidden="true"><span className="cover__blank"><span className="cover__initial">{upload.name.charAt(0).toUpperCase()}</span></span>
                      <span className="cover__progress"><span className="cover__bar cover__bar--indeterminate" /></span></span>
                    <span className="doc-card__title">{upload.name}</span>
                    <span className="status status--working">Uploading…</span>
                  </li>
                ))}
                {filtered.map((doc) => {
                  const state = documentState(doc);
                  const checked = selected.includes(doc.id);
                  return (
                    <li key={doc.id} className={checked ? "doc-card doc-card--selected" : "doc-card"} data-state={state.tone}>
                      <Link to={`/documents/${doc.id}`} className="doc-card__cover" tabIndex={-1} aria-hidden="true"><Cover document={doc} /></Link>
                      <input type="checkbox" className="doc-card__check" checked={checked} aria-label={`Select ${doc.title}`} onChange={() => toggle(doc.id)} />
                      <div className="doc-card__body">
                        <Link className="doc-card__title" to={`/documents/${doc.id}`}>{doc.title}</Link>
                        <span className="doc-card__meta">{[doc.page_count ? `${doc.page_count} ${doc.page_count === 1 ? "page" : "pages"}` : null, formatBytes(doc.size_bytes)].filter(Boolean).join(" · ")}</span>
                        {state.detail && (state.tone === "error" || state.tone === "muted") ? <span className={`doc-card__detail status-text--${state.tone}`}>{state.detail}</span> : null}
                        {state.tone !== "ready" ? (
                          <span className={`status status--${state.tone}`} title={state.detail}>
                            {state.tone === "working" || state.tone === "waiting" ? <span className="spinner spinner--small" aria-hidden="true" /> : null}{state.label}
                          </span>
                        ) : null}
                      </div>
                      <Menu label={`Options for ${doc.title}`} triggerClassName="icon-button icon-button--small doc-card__menu" items={options(doc)} />
                    </li>
                  );
                })}
                {documents.length && !filtered.length ? <li className="doc-list__empty">No documents match “{query}”.</li> : null}
                {!query ? (
                  <li className="doc-card doc-card--add">
                    <button type="button" className="add-tile" onClick={() => fileInput.current?.click()}>
                      <Icon name="plus" size={20} /><span>Add PDFs</span><span className="add-tile__hint">or drop them here</span>
                    </button>
                  </li>
                ) : null}
              </ul>
            ) : null}
            {view === "list" ? <ul className="doc-list" aria-label="Documents">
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
                return (
                  <li key={doc.id} className={checked ? "doc-row doc-row--selected" : "doc-row"} data-state={state.tone}>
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
                    <Menu label={`Options for ${doc.title}`} items={options(doc)} />
                  </li>
                );
              })}
              {documents.length && !filtered.length ? <li className="doc-list__empty">No documents match “{query}”.</li> : null}
            </ul> : null}
          </>
        ) : null}
      </div>

      {dragging ? <div className="library__drop" aria-hidden="true"><Icon name="upload" size={28} /><span>Drop to add to the library</span></div> : null}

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
