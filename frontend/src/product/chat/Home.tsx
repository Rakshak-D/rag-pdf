import { useEffect, useRef, useState, type DragEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, isAbort } from "../api/client";
import type { LibraryDocument, Note, Overview } from "../api/types";
import { useAppData } from "../AppData";
import { documentState, errorText } from "../format";
import { SetupChecklist } from "../settings/SetupChecklist";
import { Cover } from "../ui/Cover";
import { Icon } from "../ui/Icon";
import { Mark } from "../ui/Logo";
import { lastReading } from "../reading";
import type { EmptyTools } from "./ConversationView";

const SHELF = 7;

/** Above the composer of an empty chat: the mark, and setup steps if something is missing. */
export function HomeIntro() {
  return (
    <div className="home-intro">
      <Mark size={40} className="home-intro__mark" />
      <SetupChecklist />
    </div>
  );
}

/** Below the composer: what this chat answers from (your documents, by their covers), then where to start. */
export function HomeBelow({ attached, tools }: { attached: LibraryDocument[]; tools: EmptyTools }) {
  const { documents, documentsLoaded } = useAppData();
  if (!documentsLoaded) return null;
  if (!documents.length) return <FirstDocument tools={tools} />;
  return (
    <div className="home-below">
      <ScopeShelf attached={attached} tools={tools} />
      {attached.length ? <Suggestions documents={attached} onAsk={tools.ask} /> : <Resume />}
    </div>
  );
}

/** Choose documents to answer from by clicking their covers. None chosen: a general chat. */
function ScopeShelf({ attached, tools }: { attached: LibraryDocument[]; tools: EmptyTools }) {
  const { documents } = useAppData();
  const chosen = new Set(attached.map((doc) => doc.id));
  const recent = [...documents].sort((a, b) => b.updated_at - a.updated_at);
  // Chosen documents stay on the shelf even when they are not among the most recent.
  const extra = recent.filter((doc) => !chosen.has(doc.id)).slice(0, Math.max(0, SHELF - chosen.size));
  const visible = new Set([...chosen, ...extra.map((doc) => doc.id)]);
  const shown = recent.filter((doc) => visible.has(doc.id));
  const hidden = documents.length - shown.length;
  return (
    <section className="scope" aria-labelledby="scope-label">
      <div className="scope__head">
        <h2 id="scope-label" className="scope__label">{attached.length ? `Answering from ${attached.length === 1 ? "1 document" : `${attached.length} documents`}` : "Answer from"}</h2>
        {attached.length ? <button type="button" className="link-button scope__clear" onClick={() => tools.setDocuments([])}>General chat</button> : null}
      </div>
      <ul className="scope__shelf">
        {shown.map((doc, index) => {
          const state = documentState(doc);
          const on = chosen.has(doc.id);
          const usable = state.tone === "ready" || state.tone === "working" || state.tone === "waiting";
          return (
            <li key={doc.id} style={{ animationDelay: `${index * 40}ms` }}>
              <button type="button" className={on ? "scope-doc scope-doc--on" : "scope-doc"} aria-pressed={on} disabled={!usable && !on}
                onClick={() => tools.setDocuments(on ? attached.filter((item) => item.id !== doc.id).map((item) => item.id) : [...attached.map((item) => item.id), doc.id])}
                data-tip={state.tone === "ready" ? undefined : state.label}>
                <span className="scope-doc__cover"><Cover document={doc} size="small" />{on ? <span className="scope-doc__tick"><Icon name="check" size={12} /></span> : null}</span>
                <span className="scope-doc__title">{doc.title}</span>
                <span className="scope-doc__meta">{state.tone === "ready" ? `${doc.page_count ?? "?"} pp.` : state.label}</span>
              </button>
            </li>
          );
        })}
        <li style={{ animationDelay: `${shown.length * 40}ms` }}>
          <button type="button" className="scope-doc scope-doc--more" onClick={tools.pickFromLibrary}>
            <span className="scope-doc__cover scope-doc__cover--more"><Icon name={hidden > 0 ? "library" : "plus"} size={18} /></span>
            <span className="scope-doc__title">{hidden > 0 ? `${hidden} more` : "Add a PDF"}</span>
            <span className="scope-doc__meta">{hidden > 0 ? "Library" : "Upload"}</span>
          </button>
        </li>
      </ul>
    </section>
  );
}

/** Questions each attached document can answer, from its overview (written on request, then kept). */
function Suggestions({ documents, onAsk }: { documents: LibraryDocument[]; onAsk: (question: string) => void }) {
  const { status } = useAppData();
  const [overviews, setOverviews] = useState<Record<string, Overview | null>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const ready = documents.filter((doc) => documentState(doc).tone === "ready");
  const key = ready.map((doc) => doc.id).join(",");

  useEffect(() => {
    let active = true;
    for (const doc of ready) {
      if (doc.id in overviews) continue;
      api.overview(doc.id).then((value) => { if (active) setOverviews((current) => ({ ...current, [doc.id]: value })); })
        .catch(() => { if (active) setOverviews((current) => ({ ...current, [doc.id]: null })); });
    }
    return () => { active = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => controller.current?.abort(), []);

  if (!ready.length) return null;
  const missing = ready.filter((doc) => overviews[doc.id] === null);
  const questions = ready.filter((doc) => overviews[doc.id]).flatMap((doc) => (overviews[doc.id]?.questions ?? [])
    .slice(0, ready.length > 1 ? 2 : 4).map((question) => ({ question, title: doc.title })));
  const canWrite = Boolean(status?.chat_model.name);

  const suggest = async () => {
    const target = missing[0];
    if (!target) return;
    setBusy(true);
    setError(null);
    controller.current = new AbortController();
    try {
      for await (const event of api.makeOverview(target.id, controller.current.signal)) {
        if (event.type === "done" && event.overview) setOverviews((current) => ({ ...current, [target.id]: event.overview ?? null }));
        if (event.type === "error") setError(event.message);
      }
    } catch (failure) {
      if (!isAbort(failure)) setError(errorText(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="starters" aria-label="Suggested questions">
      {questions.length ? (
        <ul className="starters__list">
          {questions.map(({ question, title }, index) => (
            <li key={question} style={{ animationDelay: `${index * 50}ms` }}>
              <button type="button" className="starter" onClick={() => onAsk(question)} disabled={!canWrite}>
                <Icon name="arrowUp" size={14} className="starter__icon" />
                <span className="starter__text">{question}</span>
                {ready.length > 1 ? <span className="starter__doc">{title}</span> : null}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {missing.length && canWrite ? (
        <button type="button" className="starters__more" onClick={() => void suggest()} disabled={busy}>
          {busy ? <><span className="reading-lines" aria-hidden="true"><i /><i /><i /></span>Reading “{missing[0]?.title}”</>
            : <><Icon name="bulb" size={15} />{questions.length ? `Suggest questions for “${missing[0]?.title}”` : "Suggest questions to start with"}</>}
        </button>
      ) : null}
      {error ? <p className="starters__error" role="alert">{error}</p> : null}
    </section>
  );
}

/** Where you left off: the page you were reading, cards due, your latest notes and, where the sidebar is hidden, recent chats. Only what exists. */
function Resume() {
  const { studyDue, documents, conversations } = useAppData();
  const [notes, setNotes] = useState<Note[] | null>(null);
  useEffect(() => {
    let active = true;
    api.notes().then((value) => { if (active) setNotes(value.slice(0, 2)); }).catch(() => { if (active) setNotes([]); });
    return () => { active = false; };
  }, []);
  const place = lastReading();
  const reading = place ? documents.find((doc) => doc.id === place.id && documentState(doc).tone === "ready") : undefined;
  // Page 1 is where a document starts, not somewhere left off.
  const unfinished = reading && place && place.page > 1 && (!reading.page_count || place.page < reading.page_count) ? { doc: reading, page: place.page } : null;
  const recent = conversations.filter((item) => item.message_count > 0).slice(0, 3);
  if (!unfinished && !studyDue && !notes?.length && !recent.length) return null;
  return (
    <section className="resume" aria-label="Pick up where you left off">
      {unfinished ? (
        <Link to={`/documents/${unfinished.doc.id}?page=${unfinished.page}`} className="resume__item resume__item--reading">
          <span className="resume__cover"><Cover document={unfinished.doc} size="tiny" /></span>
          <span className="resume__text"><strong>{unfinished.doc.title}</strong>
            <span>Continue on page {unfinished.page}{unfinished.doc.page_count ? ` of ${unfinished.doc.page_count}` : ""}</span></span>
          <Icon name="right" size={15} />
        </Link>
      ) : null}
      {studyDue ? (
        <Link to="/study" className="resume__item resume__item--due">
          <span className="resume__count">{studyDue}</span>
          <span className="resume__text"><strong>{studyDue === 1 ? "card due" : "cards due"}</strong><span>Review in Study</span></span>
          <Icon name="right" size={15} />
        </Link>
      ) : null}
      {notes?.map((note) => (
        <Link key={note.id} to={note.document_id ? `/documents/${note.document_id}?page=${note.page ?? 1}&note=${note.id}` : "/notebook"}
          className={`resume__item resume__item--note resume__item--${note.color}`}>
          <span className="resume__text"><strong className="resume__quote">{note.quote || note.body}</strong>
            <span>{note.document_title ?? "Note"}{note.page ? ` · p. ${note.page}` : ""}</span></span>
        </Link>
      ))}
      {recent.length ? (
        <ul className="resume__chats" aria-label="Recent chats">
          {recent.map((item) => (
            <li key={item.id}><Link to={`/c/${item.id}`} className="resume__chat"><Icon name="chat" size={14} /><span>{item.title}</span></Link></li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

/** No documents yet: one target to drop or browse for the first PDF. */
function FirstDocument({ tools }: { tools: EmptyTools }) {
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    const files = Array.from(event.dataTransfer.files);
    if (files.length) tools.addFiles(files);
  };
  return (
    <div className="home-below">
      <button type="button" className={dragging ? "first-drop first-drop--over" : "first-drop"} onClick={() => fileInput.current?.click()}
        onDragOver={(event) => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={onDrop}>
        <span className="first-drop__icon"><Icon name="upload" size={18} /></span>
        <span className="first-drop__text"><strong>Add a PDF to answer from</strong><span>Drop it here or browse. It is read and indexed on this computer.</span></span>
      </button>
      <button type="button" className="link-button first-drop__library" onClick={() => navigate("/library")}>Open the library</button>
      <input ref={fileInput} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(event) => {
        const files = Array.from(event.target.files ?? []);
        event.target.value = "";
        if (files.length) tools.addFiles(files);
      }} />
    </div>
  );
}
