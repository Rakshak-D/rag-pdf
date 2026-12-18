import { EngineImage } from "../EngineImage";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, isAbort } from "../api/client";
import type { Asked, Conversation, ConversationSummary, LibraryDocument, Note, NoteColor, Overview, Quote, Source } from "../api/types";
import { useAppData } from "../AppData";
import { ConversationView, type OpenSource, type PendingQuestion } from "../chat/ConversationView";
import { Markdown } from "../chat/Markdown";
import { errorText, formatDate } from "../format";
import { download } from "../ui/download";
import { Icon } from "../ui/Icon";
import { Menu } from "../ui/Menu";

export const COLORS: Array<{ value: NoteColor; label: string }> = [
  { value: "yellow", label: "Yellow" }, { value: "green", label: "Green" }, { value: "blue", label: "Blue" }, { value: "pink", label: "Pink" },
];

/* ------------------------------------------------------------------ Ask */

interface AskPanelProps {
  document: LibraryDocument;
  quote: Asked | null;
  onQuoteChange: (quote: Asked | null) => void;
  onOpenQuote: (quote: Quote) => void;
  pending: PendingQuestion | null;
  onPendingSent: (id: number) => void;
  /** A citation in an answer was chosen. */
  onCitation: (chip: { messageId: string; n: number }, source: Source) => void;
  /** Another conversation was chosen, so the citation shown no longer belongs to what is on screen. */
  onSwitchConversation: () => void;
  activeSource: { messageId: string; n: number } | null;
}

/** A conversation about this document, beside the page. */
export function AskPanel({ document, quote, onQuoteChange, onOpenQuote, pending, onPendingSent, onCitation, onSwitchConversation,
  activeSource }: AskPanelProps) {
  const [conversations, setConversations] = useState<ConversationSummary[] | null>(null);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [created, setCreated] = useState<Conversation | null>(null);
  const [fresh, setFresh] = useState(0);
  const { refreshConversations } = useAppData();

  useEffect(() => {
    let active = true;
    api.conversations(document.id).then((items) => {
      if (!active) return;
      setConversations(items);
      setConversationId((current) => current ?? items[0]?.id ?? null);
    }).catch(() => { if (active) setConversations([]); });
    return () => { active = false; };
  }, [document.id]);

  const onCreated = useCallback((conversation: Conversation) => {
    setCreated(conversation);
    setConversationId(conversation.id);
    setConversations((items) => [{ id: conversation.id, title: conversation.title, created_at: conversation.created_at,
      updated_at: conversation.updated_at, document_count: conversation.documents.length, message_count: 0,
      document_ids: conversation.documents.map((doc) => doc.id) }, ...(items ?? [])]);
    void refreshConversations();
  }, [refreshConversations]);

  const current = conversations?.find((item) => item.id === conversationId);
  if (conversations === null) return <div className="panel-state" role="status"><span className="spinner" aria-hidden="true" />Loading…</div>;
  return (
    <div className="ask-panel">
      <div className="ask-panel__bar">
        <Menu
          label="Conversations about this document"
          triggerClassName="ask-panel__switch"
          trigger={<><span>{current ? current.title : "New conversation"}</span><Icon name="down" size={12} /></>}
          align="start"
          items={[
            { label: "New conversation", icon: "plus", onSelect: () => { onSwitchConversation(); setConversationId(null); setCreated(null); setFresh((value) => value + 1); } },
            ...conversations.slice(0, 12).map((item) => ({ label: item.title, icon: item.id === conversationId ? "check" as const : "chat" as const,
              onSelect: () => { if (item.id !== conversationId) onSwitchConversation(); setConversationId(item.id); } })),
          ]}
        />
        {conversationId ? <Link className="icon-button icon-button--small" to={`/c/${conversationId}`} aria-label="Open in chat" data-tip="Open in chat">
          <Icon name="external" size={14} /></Link> : null}
      </div>
      <ConversationView
        key={conversationId ?? `new-${fresh}`}
        conversationId={conversationId}
        draftKey={conversationId ?? `doc:${document.id}`}
        initialConversation={created}
        initialDocuments={[document.id]}
        onCreated={onCreated}
        onOpenSource={(open: OpenSource) => onCitation({ messageId: open.messageId, n: open.source.n }, open.source)}
        activeSource={activeSource}
        quote={quote}
        quoteKey={`reader:${document.id}`}
        onQuoteChange={onQuoteChange}
        onOpenQuote={onOpenQuote}
        pending={pending}
        onPendingSent={onPendingSent}
        hideDocuments
        className="conversation--panel"
        focusKey={`doc-${document.id}`}
        autoFocus={false}
        empty={<div className="panel-intro">
          <h2>Ask about this document</h2>
        </div>}
      />
    </div>
  );
}

/* ------------------------------------------------------------------ Notes */

interface NotesPanelProps {
  document: LibraryDocument;
  notes: Note[];
  focused: string | null;
  onFocus: (note: Note) => void;
  onChanged: () => void;
  onAsk: (note: Note) => void;
}

export function NotesPanel({ document, notes, focused, onFocus, onChanged, onAsk }: NotesPanelProps) {
  const { notify } = useAppData();
  const navigate = useNavigate();
  const [draft, setDraft] = useState("");
  const list = useRef<HTMLOListElement>(null);
  useEffect(() => {
    if (focused) list.current?.querySelector<HTMLElement>(`[data-note="${focused}"]`)?.scrollIntoView({ block: "nearest", behavior: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
  }, [focused]);

  const addNote = async () => {
    if (!draft.trim()) return;
    try {
      await api.createNote({ kind: "note", body: draft.trim(), document_id: document.id, page: 1 });
      setDraft("");
      onChanged();
    } catch (error) { notify(errorText(error), "error"); }
  };

  return (
    <div className="notes-panel">
      <div className="notes-panel__head">
        <span>{notes.length ? `${notes.length} ${notes.length === 1 ? "note" : "notes"}` : "No notes yet"}</span>
        {notes.length ? (
          <>
            <button type="button" className="link-button" onClick={() => navigate("/study", { state: { fromNotes: notes.filter((note) => note.quote && note.kind !== "figure").map((note) => note.id), title: document.title } })}>
              <Icon name="cards" size={14} />Flashcards
            </button>
            <button type="button" className="link-button" onClick={() => download(api.exportNotesUrl(document.id))}><Icon name="download" size={14} />Export</button>
          </>
        ) : null}
      </div>
      {!notes.length ? (
        <p className="panel-hint">No notes on this document yet.</p>
      ) : null}
      <ol className="notes-panel__list" ref={list}>
        {notes.map((note) => <NoteCard key={note.id} note={note} focused={note.id === focused} onFocus={() => onFocus(note)}
          onChanged={onChanged} onAsk={() => onAsk(note)} />)}
      </ol>
      <form className="notes-panel__new" onSubmit={(event) => { event.preventDefault(); void addNote(); }}>
        <label className="visually-hidden" htmlFor="new-note">New note about this document</label>
        <textarea id="new-note" value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="Write a note about this document…" rows={2}
          onKeyDown={(event) => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); void addNote(); } }} />
        <button type="submit" className="button button--small" disabled={!draft.trim()}>Add note</button>
      </form>
    </div>
  );
}

export function NoteCard({ note, focused, onFocus, onChanged, onAsk, showDocument = false }: {
  note: Note; focused: boolean; onFocus: () => void; onChanged: () => void; onAsk?: () => void; showDocument?: boolean;
}) {
  const { notify } = useAppData();
  const navigate = useNavigate();
  const [body, setBody] = useState(note.body);
  const [editing, setEditing] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { setBody(note.body); }, [note.body]);
  useEffect(() => { if (editing) field.current?.focus(); }, [editing]);
  useEffect(() => { if (focused && (note.kind === "highlight" || note.kind === "figure") && !note.body) setEditing(true); }, [focused, note.kind, note.body]);

  const save = async (changes: { body?: string; color?: NoteColor }) => {
    try {
      await api.updateNote(note.id, changes);
      onChanged();
    } catch (error) { notify(errorText(error), "error"); }
  };
  const remove = async () => {
    try {
      await api.deleteNote(note.id);
      onChanged();
      notify("Note deleted.");
    } catch (error) { notify(errorText(error), "error"); }
  };
  return (
    <li className={`note-card note-card--${note.kind === "note" || note.kind === "answer" ? note.kind : note.color}${focused ? " note-card--focused" : ""}`} data-note={note.id}>
      <div className="note-card__meta">
        <span className="note-card__kind">{note.kind === "highlight" ? "Highlight" : note.kind === "figure" ? "Figure" : note.kind === "passage" ? "Saved passage" : note.kind === "answer" ? "Saved answer" : "Note"}</span>
        {showDocument && note.document_title ? <span className="note-card__doc">{note.document_title}</span> : null}
        {note.page && note.kind !== "note" ? <button type="button" className="link-button" onClick={onFocus}>p. {note.page}</button> : null}
        <span className="note-card__date">{formatDate(note.updated_at)}</span>
        <Menu label="Note options" triggerClassName="icon-button icon-button--small" items={[
          ...(note.kind === "highlight" || note.kind === "passage" || note.kind === "figure" ? COLORS.map((color) => ({
            label: `${color.label}${color.value === note.color ? " (current)" : ""}`, icon: "highlight" as const, onSelect: () => void save({ color: color.value }) })) : []),
          ...(onAsk && note.kind === "figure" && note.document_id ? [{ label: "Ask about this figure", icon: "chat" as const, onSelect: onAsk }]
            : onAsk && note.quote && note.kind !== "figure" ? [{ label: "Ask about this passage", icon: "chat" as const, onSelect: onAsk }] : []),
          { label: "Edit note", icon: "edit", onSelect: () => setEditing(true) },
          { label: "Delete", icon: "trash", danger: true, onSelect: () => void remove() },
        ]} />
      </div>
      {note.kind === "figure" && note.has_image ? (
        <button type="button" className="note-card__figure" onClick={onFocus} disabled={!note.document_id}
          aria-label={note.document_id ? `Open the figure on page ${note.page}` : `Figure from page ${note.page} of a removed document`}>
          <EngineImage src={api.noteImageUrl(note.id)} alt={note.quote || "Saved figure"} loading="lazy" />
        </button>
      ) : null}
      {note.quote ? (
        <button type="button" className={note.kind === "figure" ? "note-card__caption" : "note-card__quote"} onClick={onFocus} disabled={!note.document_id}>{note.quote}</button>
      ) : null}
      {note.kind === "answer" ? (
        <div className="note-card__answer">
          <Markdown text={note.body} sourceCount={note.sources.reduce((max, source) => Math.max(max, source.n), 0)}
            onCitation={(n) => {
              const source = note.sources.find((item) => item.n === n);
              if (source) navigate(`/documents/${source.document_id}?page=${source.page}`, { state: { highlight: { page: source.page, rects: source.rects } } });
            }}
            citedLabel={(n) => { const source = note.sources.find((item) => item.n === n); return source ? `Source ${n}: ${source.document_title}, page ${source.page}` : `Source ${n}`; }} />
        </div>
      ) : editing ? (
        <textarea ref={field} className="note-card__editor" value={body} rows={3} aria-label="Note text"
          placeholder="Add your thoughts…"
          onChange={(event) => setBody(event.target.value)}
          onBlur={() => { setEditing(false); if (body.trim() !== note.body) void save({ body: body.trim() }); }}
          onKeyDown={(event) => {
            if (event.key === "Escape") { setBody(note.body); setEditing(false); }
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) event.currentTarget.blur();
          }} />
      ) : body ? (
        <p className="note-card__body" onDoubleClick={() => setEditing(true)}>{body}</p>
      ) : (
        <button type="button" className="note-card__add" onClick={() => setEditing(true)}>Add a note</button>
      )}
    </li>
  );
}

/* ------------------------------------------------------------------ Overview */

interface OverviewPanelProps {
  document: LibraryDocument;
  onOpenSource: (source: Source) => void;
  onAsk: (question: string) => void;
}

export function OverviewPanel({ document, onOpenSource, onAsk }: OverviewPanelProps) {
  const { status } = useAppData();
  const navigate = useNavigate();
  const [overview, setOverview] = useState<Overview | null | undefined>(undefined);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);

  useEffect(() => {
    let active = true;
    setOverview(undefined);
    api.overview(document.id).then((value) => { if (active) setOverview(value); }).catch(() => { if (active) setOverview(null); });
    return () => { active = false; controller.current?.abort(); };
  }, [document.id]);

  const write = async () => {
    controller.current?.abort();
    controller.current = new AbortController();
    setBusy("Choosing passages from across the document…");
    setError(null);
    try {
      for await (const event of api.makeOverview(document.id, controller.current.signal)) {
        if (event.type === "progress" && event.stage === "writing") setBusy(`Reading ${event.passages ?? ""} passages and writing…`);
        if (event.type === "done" && event.overview) setOverview(event.overview);
        if (event.type === "error") setError(event.message);
      }
    } catch (failure) {
      if (!isAbort(failure)) setError(errorText(failure));
    } finally {
      setBusy(null);
    }
  };
  const ready = document.status === "ready" && document.chunk_count > 0;
  const canWrite = ready && Boolean(status?.chat_model.name);
  const sources = overview?.sources ?? [];
  const byNumber = new Map(sources.map((source) => [source.n, source]));
  const cite = (n: number) => { const source = byNumber.get(n); if (source) onOpenSource(source); };
  const label = (n: number) => { const source = byNumber.get(n); return source ? `Source ${n}: page ${source.page}` : `Source ${n}`; };

  if (overview === undefined) return <div className="panel-state" role="status"><span className="spinner" aria-hidden="true" />Loading…</div>;
  return (
    <div className="overview-panel">
      {busy ? (
        <div className="overview-panel__busy" role="status">
          <span className="reading-lines" aria-hidden="true"><i /><i /><i /></span>
          <span>{busy}</span>
          <button type="button" className="link-button" onClick={() => controller.current?.abort()}>Stop</button>
        </div>
      ) : null}
      {error ? <p className="overview-panel__error" role="alert">{error}</p> : null}
      {overview ? (
        <>
          <section>
            <h2 className="panel-heading">Summary</h2>
            <div className="overview-panel__summary"><Markdown text={overview.summary} sourceCount={sources.length} onCitation={cite} citedLabel={label} /></div>
          </section>
          {overview.key_points.length ? (
            <section>
              <h2 className="panel-heading">Key points</h2>
              <ul className="key-points">
                {overview.key_points.map((point) => (
                  <li key={point.text}><Markdown text={point.text} sourceCount={sources.length} onCitation={cite} citedLabel={label} /></li>
                ))}
              </ul>
            </section>
          ) : null}
          {overview.questions.length ? (
            <section>
              <h2 className="panel-heading">Questions to ask</h2>
              <ul className="suggestions__list suggestions__list--stacked">
                {overview.questions.map((question) => (
                  <li key={question}><button type="button" className="suggestion" onClick={() => onAsk(question)} disabled={!canWrite}><span>{question}</span></button></li>
                ))}
              </ul>
            </section>
          ) : null}
          <p className="overview-panel__provenance">
            Written by {overview.model.replace(/:latest$/, "")} from {sources.length} passages sampled across the document, {formatDate(overview.created_at)}.
            {overview.stale ? " The document was prepared again since then." : ""}
            {canWrite && !busy ? <> <button type="button" className="link-button" onClick={() => void write()}>Write again</button></> : null}
          </p>
        </>
      ) : !busy ? (
        <div className="panel-intro">
          <h2>Overview</h2>
          <p>A summary, cited key points and questions to ask, written from passages across the document.</p>
          <button type="button" className="button button--primary" onClick={() => void write()} disabled={!canWrite}>
            <Icon name="bulb" size={16} />Write overview
          </button>
          {!ready ? <p className="panel-hint">Available once the document is ready.</p> : null}
        </div>
      ) : null}
      <section className="overview-panel__tools">
        <h2 className="panel-heading">Work with this document</h2>
        <div className="tool-links">
          <button type="button" className="tool-link" disabled={!ready} onClick={() => navigate("/study", { state: { fromDocument: document.id } })}>
            <Icon name="cards" size={18} /><span><strong>Make flashcards</strong><span>Cards checked against the passages they come from</span></span>
          </button>
          <button type="button" className="tool-link" disabled={!ready} onClick={() => navigate("/compare", { state: { fromDocument: document.id } })}>
            <Icon name="table" size={18} /><span><strong>Compare with other documents</strong><span>The same facts from several PDFs in one table</span></span>
          </button>
        </div>
      </section>
    </div>
  );
}
