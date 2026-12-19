import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Note, NoteColor, NoteKind } from "../api/types";
import { useAppData } from "../AppData";
import { clearDraft, getDraft, setDraft } from "../chat/drafts";
import { errorText } from "../format";
import { Cover } from "../ui/Cover";
import { download } from "../ui/download";
import { Header } from "../ui/Header";
import { Icon, type IconName } from "../ui/Icon";
import { COLORS, NoteCard } from "../viewer/ReaderPanels";

// Follow chat's in-memory retention policy, including in paired mode.
const NOTE_DRAFT = "notebook:new";
let savingNote: Promise<unknown> | null = null;

const KINDS: Array<{ value: NoteKind; label: string; icon: IconName }> = [
  { value: "highlight", label: "Highlights", icon: "highlight" }, { value: "figure", label: "Figures", icon: "crop" }, { value: "passage", label: "Saved passages", icon: "bookmark" },
  { value: "answer", label: "Saved answers", icon: "chat" }, { value: "note", label: "Your notes", icon: "note" },
];

/** Everything kept while reading: filter by kind, colour or document; write your own notes. */
export function NotebookScreen() {
  const { documents, notify } = useAppData();
  const navigate = useNavigate();
  const [notes, setNotes] = useState<Note[] | null>(null);
  const [kind, setKind] = useState<NoteKind | "all">("all");
  const [color, setColor] = useState<NoteColor | null>(null);
  const [documentId, setDocumentId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [writing, setWriting] = useState(() => Boolean(getDraft(NOTE_DRAFT).text));

  const request = useRef(0);
  const load = useCallback(async () => {
    const sequence = ++request.current;
    try {
      const result = await api.notes();
      if (request.current === sequence) setNotes(result);
    } catch (error) {
      if (request.current === sequence) { notify(errorText(error), "error"); setNotes([]); }
    }
  }, [notify]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === "n" && !event.ctrlKey && !event.metaKey && !event.altKey
        && !(event.target instanceof HTMLElement && (["INPUT", "TEXTAREA"].includes(event.target.tagName) || event.target.isContentEditable))) {
        event.preventDefault();
        setWriting(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const all = notes ?? [];
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return all.filter((note) => (kind === "all" || note.kind === kind) && (!documentId || note.document_id === documentId)
      && (!color || ((note.kind === "highlight" || note.kind === "passage" || note.kind === "figure") && note.color === color))
      && (!needle || `${note.quote} ${note.body} ${note.document_title ?? ""}`.toLowerCase().includes(needle)));
  }, [all, kind, documentId, color, query]);
  const groups = useMemo(() => {
    const map = new Map<string, { title: string; documentId: string | null; notes: Note[] }>();
    for (const note of filtered) {
      const key = note.document_id ?? (note.kind === "answer" ? "answers" : note.document_title ? `removed-${note.document_title}` : "loose");
      const title = note.document_title ?? (note.kind === "answer" ? "Saved answers" : "Your notes");
      const group = map.get(key) ?? { title, documentId: note.document_id, notes: [] };
      group.notes.push(note);
      map.set(key, group);
    }
    for (const group of map.values()) group.notes.sort((a, b) => (a.page ?? 0) - (b.page ?? 0) || a.created_at - b.created_at);
    return [...map.entries()];
  }, [filtered]);
  const byDocument = useMemo(() => {
    const counts = new Map<string, number>();
    for (const note of all) if (note.document_id) counts.set(note.document_id, (counts.get(note.document_id) ?? 0) + 1);
    return documents.filter((doc) => counts.has(doc.id)).map((doc) => ({ doc, count: counts.get(doc.id) ?? 0 }));
  }, [all, documents]);
  // Cards are checked against wording, so a figure's caption is not enough to write them from.
  const quoted = filtered.filter((note) => note.quote && note.document_id && note.kind !== "figure");
  const count = (value: NoteKind) => all.filter((note) => note.kind === value).length;
  const colorCount = (value: NoteColor) => all.filter((note) => (note.kind === "highlight" || note.kind === "passage" || note.kind === "figure") && note.color === value).length;
  const filtering = kind !== "all" || color !== null || documentId !== null || query.trim() !== "";
  const docById = new Map(documents.map((doc) => [doc.id, doc]));

  return (
    <div className="screen notebook">
      <Header title="Notebook"
        meta={notes === null ? null : all.length ? `${filtering ? `${filtered.length} of ` : ""}${all.length} ${all.length === 1 ? "entry" : "entries"}` : null}
        actions={<>
          {quoted.length ? (
            <button type="button" className="button button--ghost" onClick={() => navigate("/study", { state: { fromNotes: quoted.map((note) => note.id), title: "From my notebook" } })}>
              <Icon name="cards" size={15} />Flashcards
            </button>
          ) : null}
          {all.length ? (
            <button type="button" className="button button--ghost" onClick={() => download(api.exportNotesUrl(documentId ?? undefined))}>
              <Icon name="download" size={15} />Export
            </button>
          ) : null}
          <button type="button" className="button button--primary" onClick={() => setWriting(true)} data-tip="New note (N)"><Icon name="plus" size={15} />New note</button>
        </>} />
      <div className="notebook__layout">
        {all.length ? (
          <nav className="notebook__index" aria-label="Filter notes">
            <label className="search-field">
              <Icon name="search" size={14} />
              <span className="visually-hidden">Search notes</span>
              <input type="search" value={query} placeholder="Search notes" onChange={(event) => setQuery(event.target.value)} />
            </label>
            <div className="index-group">
              <button type="button" className={kind === "all" ? "index-item index-item--on" : "index-item"} aria-pressed={kind === "all"}
                onClick={() => setKind("all")}>
                <Icon name="layers" size={15} /><span className="index-item__title">Everything</span><span className="index-item__count">{all.length}</span>
              </button>
              {KINDS.filter((item) => count(item.value)).map((item) => (
                <button key={item.value} type="button" className={kind === item.value ? "index-item index-item--on" : "index-item"}
                  aria-pressed={kind === item.value} onClick={() => setKind(kind === item.value ? "all" : item.value)}>
                  <Icon name={item.icon} size={15} /><span className="index-item__title">{item.label}</span><span className="index-item__count">{count(item.value)}</span>
                </button>
              ))}
            </div>
            {COLORS.some((item) => colorCount(item.value)) ? (
              <div className="index-group">
                <h2 className="index-group__label">Colour</h2>
                <div className="color-filter">
                  {COLORS.filter((item) => colorCount(item.value)).map((item) => (
                    <button key={item.value} type="button" className={`color-filter__item${color === item.value ? " color-filter__item--on" : ""}`}
                      aria-pressed={color === item.value} aria-label={`${item.label} highlights, ${colorCount(item.value)}`}
                      onClick={() => setColor(color === item.value ? null : item.value)}>
                      <span className={`swatch swatch--${item.value}`} aria-hidden="true" />{colorCount(item.value)}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}
            {byDocument.length ? (
              <div className="index-group">
                <h2 className="index-group__label">Documents</h2>
                {byDocument.map(({ doc, count: total }) => (
                  <button key={doc.id} type="button" className={documentId === doc.id ? "index-item index-item--on" : "index-item"}
                    aria-pressed={documentId === doc.id} onClick={() => setDocumentId(documentId === doc.id ? null : doc.id)}>
                    <Cover document={doc} size="tiny" /><span className="index-item__title">{doc.title}</span><span className="index-item__count">{total}</span>
                  </button>
                ))}
              </div>
            ) : null}
            {filtering ? (
              <button type="button" className="link-button notebook__reset" onClick={() => { setKind("all"); setColor(null); setDocumentId(null); setQuery(""); }}>Show everything</button>
            ) : null}
          </nav>
        ) : null}

        <div className="notebook__stream">
          {writing ? <NoteWriter onSaved={() => { setWriting(false); void load(); }} onCancel={() => { clearDraft(NOTE_DRAFT); setWriting(false); }} /> : null}
          {notes === null ? <p className="muted-state" role="status"><span className="spinner" aria-hidden="true" />Loading…</p> : null}
          {notes && !notes.length && !writing ? (
            <div className="notebook__empty">
              <span className="notebook__empty-art" aria-hidden="true"><i /><i /><i /></span>
              <h2>Nothing kept yet</h2>
              <p>Highlights from the reader, passages saved from answers and answers you keep collect here.</p>
              {documents.length ? (
                <ul className="notebook__open" aria-label="Open a document">
                  {documents.slice(0, 4).map((doc, index) => (
                    <li key={doc.id} style={{ animationDelay: `${index * 50}ms` }}>
                      <Link to={`/documents/${doc.id}`} className="scope-doc"><span className="scope-doc__cover"><Cover document={doc} size="small" /></span>
                        <span className="scope-doc__title">{doc.title}</span></Link>
                    </li>
                  ))}
                </ul>
              ) : <p><Link to="/library">Add a PDF to the library</Link> to start reading.</p>}
            </div>
          ) : null}
          {all.length && !filtered.length ? <p className="muted-state">No notes match.</p> : null}
          {groups.map(([key, group], groupIndex) => {
            const doc = group.documentId ? docById.get(group.documentId) : undefined;
            return (
              <section key={key} className="notebook__group" aria-label={group.title} style={{ animationDelay: `${groupIndex * 60}ms` } as CSSProperties}>
                <h2 className="notebook__group-title">
                  {doc ? <Cover document={doc} size="tiny" /> : <Icon name={key === "answers" ? "chat" : "note"} size={16} />}
                  {group.documentId ? <Link to={`/documents/${group.documentId}`}>{group.title}</Link> : <span>{group.title}</span>}
                  <span className="notebook__group-count">{group.notes.length}</span>
                </h2>
                <ol className="note-grid">
                  {group.notes.map((note) => (
                    <NoteCard key={note.id} note={note} focused={false} onChanged={() => void load()}
                      onFocus={() => note.document_id ? navigate(`/documents/${note.document_id}?page=${note.page ?? 1}&note=${note.id}`)
                        : note.conversation_id ? navigate(`/c/${note.conversation_id}`) : undefined} />
                  ))}
                </ol>
              </section>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/** A note of your own: it grows as you type; Ctrl+Enter keeps it, Escape puts it away. */
function NoteWriter({ onSaved, onCancel }: { onSaved: () => void; onCancel: () => void }) {
  const { notify } = useAppData();
  const [text, setText] = useState(() => getDraft(NOTE_DRAFT).text);
  const [pending, setPending] = useState(() => savingNote);
  const busy = pending !== null;
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { field.current?.focus(); }, []);
  useEffect(() => {
    const element = field.current;
    if (!element) return;
    element.style.height = "0px";
    element.style.height = `${Math.max(88, Math.min(element.scrollHeight, 420))}px`;
  }, [text]);
  const save = () => {
    if (!text.trim() || savingNote) return;
    savingNote = api.createNote({ kind: "note", body: text.trim() }).then(() => {
      clearDraft(NOTE_DRAFT);
    }).finally(() => { savingNote = null; });
    setPending(savingNote);
  };
  useEffect(() => {
    if (!pending) return;
    let current = true;
    pending.then(() => { if (current) onSaved(); }, (error) => {
      if (current) { notify(errorText(error), "error"); setPending(null); }
    });
    return () => { current = false; };
  }, [pending, onSaved, notify]);
  return (
    <form className="writer" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <label className="visually-hidden" htmlFor="notebook-new">New note</label>
      <textarea id="notebook-new" ref={field} value={text} readOnly={busy} onChange={(event) => {
        setDraft(NOTE_DRAFT, { text: event.target.value });
        setText(event.target.value);
      }} placeholder="Write a note…"
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); void save(); }
          if (event.key === "Escape" && !text.trim()) { event.preventDefault(); onCancel(); }
        }} />
      <div className="writer__bar">
        <span className="writer__hint"><kbd>Ctrl</kbd><kbd>Enter</kbd> to keep</span>
        <button type="button" className="button button--small button--ghost" disabled={busy} onClick={onCancel}>Cancel</button>
        <button type="submit" className="button button--small button--primary" disabled={!text.trim() || busy}>Keep note</button>
      </div>
    </form>
  );
}
