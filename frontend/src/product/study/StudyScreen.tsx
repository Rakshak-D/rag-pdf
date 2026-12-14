import { EngineImage } from "../EngineImage";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api, isAbort } from "../api/client";
import type { Card, Deck, DeckSummary, StudyActivity } from "../api/types";
import { useAppData } from "../AppData";
import { errorText } from "../format";
import { Confirm, Dialog } from "../ui/Dialog";
import { markEvidence } from "../ui/evidence";
import { Header } from "../ui/Header";
import { Icon } from "../ui/Icon";
import { Menu } from "../ui/Menu";
import { Select } from "../ui/Select";
import { SourcePicker } from "../ui/SourcePicker";
import { CardMaker } from "./CardMaker";

type Grade = "again" | "hard" | "good" | "easy";
const GRADES: Array<{ value: Grade; label: string }> = [
  { value: "again", label: "Again" }, { value: "hard", label: "Hard" }, { value: "good", label: "Good" }, { value: "easy", label: "Easy" },
];
/** Days per Leitner box, as the server schedules them (backend/product/studio.py, INTERVALS). */
const INTERVALS = [0, 1, 2, 4, 8, 16, 32, 64];

/** When a card comes back after each grade, from its current box. */
export function nextInterval(box: number, grade: Grade): string {
  let seconds: number;
  if (grade === "again") seconds = 600;
  else if (grade === "hard") seconds = Math.max(600, (INTERVALS[Math.max(1, box)] ?? 1) * 86400 / 2);
  else seconds = (INTERVALS[Math.min(INTERVALS.length - 1, box + (grade === "good" ? 1 : 2))] ?? 1) * 86400;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h`;
  const days = Math.round(seconds / 86400);
  return days === 1 ? "1 day" : `${days} days`;
}

/** A practice round: these two answers only decide whether a card comes round again. */
const PRACTICE: Array<{ value: Grade; label: string }> = [{ value: "again", label: "Missed it" }, { value: "good", label: "Got it" }];
const PRACTICE_SIZE = 20;

interface MakeState { fromDocument?: string; fromNotes?: string[]; title?: string }
interface ReviewItem { deckId: string; deckTitle: string; card: Card }
interface Session { practice: boolean; title: string; items: ReviewItem[] }

/** "in 10 minutes", "today at 4:00 PM", "tomorrow", "Thursday", "12 Mar". */
export function whenDue(seconds: number, now = Date.now()): string {
  const at = new Date(seconds * 1000);
  const minutes = Math.round((seconds * 1000 - now) / 60000);
  if (minutes <= 0) return "now";
  if (minutes < 60) return `in ${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
  const day = (value: Date) => Date.UTC(value.getFullYear(), value.getMonth(), value.getDate()) / 86400000;
  const days = day(at) - day(new Date(now));
  if (days === 0) return `today at ${at.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`;
  if (days === 1) return "tomorrow";
  if (days < 7) return at.toLocaleDateString(undefined, { weekday: "long" });
  return at.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** Cards to practise: a shuffled round of at most twenty. */
function round(items: ReviewItem[]): ReviewItem[] {
  const shuffled = [...items];
  for (let i = shuffled.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [shuffled[i], shuffled[j]] = [shuffled[j] as ReviewItem, shuffled[i] as ReviewItem];
  }
  return shuffled.slice(0, PRACTICE_SIZE);
}

/** Flashcard decks made from documents or notes, reviewed with spaced repetition. */
export function StudyScreen() {
  const location = useLocation();
  const navigate = useNavigate();
  const { refreshStudy, notify } = useAppData();
  const [decks, setDecks] = useState<DeckSummary[] | null>(null);
  const [activity, setActivity] = useState<StudyActivity | null>(null);
  const initial = location.state as MakeState | null;
  const [seed] = useState<MakeState>(() => initial ?? {});
  const [building, setBuilding] = useState(Boolean(initial?.fromDocument || initial?.fromNotes));
  const [session, setSession] = useState<Session | null>(null);

  const load = useCallback(async () => {
    try { setDecks((await api.decks()).decks); } catch { setDecks([]); }
    try { setActivity(await api.studyActivity()); } catch { setActivity(null); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { if (initial?.fromDocument || initial?.fromNotes) navigate(".", { replace: true, state: null }); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const due = (decks ?? []).reduce((sum, deck) => sum + deck.due, 0);
  const total = (decks ?? []).reduce((sum, deck) => sum + deck.total, 0);
  const made = (deck: Deck) => { void refreshStudy(); navigate(`/study/${deck.id}`); };
  const difficult = (decks ?? []).reduce((sum, deck) => sum + (deck.difficult ?? 0), 0);
  const upcoming = (decks ?? []).map((deck) => deck.next_due).filter((value): value is number => typeof value === "number");
  const nextDue = upcoming.length ? Math.min(...upcoming) : null;
  const start = async (kind: "due" | "practice" | "difficult") => {
    try {
      const wanted = (decks ?? []).filter((deck) => (kind === "due" ? deck.due : kind === "difficult" ? deck.difficult : deck.total));
      const full = await Promise.all(wanted.map((deck) => api.deck(deck.id)));
      const now = Date.now() / 1000;
      const items = full.flatMap((deck) => deck.cards
        .filter((card) => (kind === "due" ? card.due_at <= now : kind === "difficult" ? card.lapses > 0 : true))
        .map((card) => ({ deckId: deck.id, deckTitle: deck.title, card })));
      setSession(kind === "due"
        ? { practice: false, title: "Due cards", items: items.sort((a, b) => a.card.due_at - b.card.due_at) }
        : { practice: true, title: kind === "difficult" ? "Difficult cards" : "Practice", items: round(items) });
    } catch (error) { notify(errorText(error), "error"); }
  };

  if (session) {
    return <Review title={session.title} items={session.items} practice={session.practice}
      onDone={() => { setSession(null); void load(); void refreshStudy(); }} />;
  }
  if (decks && !decks.length) {
    return (
      <div className="screen study">
        <Header title="Study" />
        <div className="screen__body">
          <div className="study-first">
            <DeckBuilder initial={seed} onMade={made} />
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className="screen study">
      <Header title="Study" meta={decks ? `${decks.length} ${decks.length === 1 ? "deck" : "decks"} · ${total} ${total === 1 ? "card" : "cards"}` : null}
        actions={<button type="button" className="button" onClick={() => setBuilding(true)}><Icon name="plus" size={15} />New deck</button>} />
      <div className="screen__body">
        <div className="screen__inner" style={{ "--content": "1080px" } as CSSProperties}>
          {decks === null ? <p className="muted-state" role="status"><span className="spinner" aria-hidden="true" />Loading…</p> : null}
          {decks?.length ? <Today activity={activity} due={due} difficult={difficult} total={total} nextDue={nextDue}
            onStart={(kind) => void start(kind)} /> : null}
          {decks?.length ? (
            <section aria-labelledby="decks-heading">
              <h2 className="section-label" id="decks-heading">Decks</h2>
              <ul className="deck-grid">
                {decks.map((deck, index) => (
                  <li key={deck.id} style={{ animationDelay: `${index * 45}ms` }}>
                    <Link to={`/study/${deck.id}`} className={deck.due ? "deck deck--due" : "deck"}>
                      <span className="deck__stack" aria-hidden="true"><i /><i /><i /></span>
                      <span className="deck__title">{deck.title}</span>
                      <span className="deck__meta">{deck.total} {deck.total === 1 ? "card" : "cards"}{deck.new ? ` · ${deck.new} not reviewed yet` : ""}</span>
                      <span className="deck__foot">
                        <span className={deck.due ? "deck__due deck__due--on" : "deck__due"}>{deck.due ? `${deck.due} due now`
                          : deck.next_due ? `Next review ${whenDue(deck.next_due)}` : "No cards yet"}</span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      </div>
      <Dialog open={building} title={seed.fromNotes?.length ? "Flashcards from your notes" : "New deck"} size="large" onClose={() => setBuilding(false)} actions={null}>
        {building ? <DeckBuilder initial={seed} onMade={(deck) => { setBuilding(false); made(deck); }} inDialog /> : null}
      </Dialog>
    </div>
  );
}

/** The next thing to do, then what is coming, with the record of past reviews folded away. */
function Today({ activity, due, difficult, total, nextDue, onStart }: {
  activity: StudyActivity | null; due: number; difficult: number; total: number; nextDue: number | null;
  onStart: (kind: "due" | "practice" | "difficult") => void;
}) {
  const weeks = useMemo(() => {
    // The last twelve weeks as columns, Monday first; future days of this week stay empty.
    const days = activity?.days ?? [];
    const offset = (new Date().getDay() + 6) % 7;
    const cells = [...days, ...Array.from({ length: 6 - offset }, () => -1)];
    const columns: number[][] = [];
    for (let start = cells.length - 84; start < cells.length; start += 7) columns.push(cells.slice(start, start + 7));
    return columns;
  }, [activity?.days]);
  const busiest = Math.max(1, ...(activity?.days ?? []));
  const coming = (activity?.forecast ?? []).slice(1, 8).map((count, index) => ({ count, date: new Date(Date.now() + (index + 1) * 86400000), index }))
    .filter((day) => day.count > 0);
  return (
    <section className="today" aria-label="Today">
      <div className="today__next">
        <div>
          <h2 className="today__headline">{due ? `${due} ${due === 1 ? "card is" : "cards are"} due` : "Nothing is due"}</h2>
          <p className="today__sub">{[due ? "" : nextDue ? `Next review ${whenDue(nextDue)}` : "",
            activity?.reviewed_today ? `${activity.reviewed_today} reviewed today` : ""].filter(Boolean).join(" · ")}</p>
        </div>
        <div className="today__actions">
          {due ? <button type="button" className="button button--hl" onClick={() => onStart("due")}><Icon name="play" size={13} />Review {due} due</button> : null}
          <button type="button" className={due ? "button" : "button button--hl"} disabled={!total} onClick={() => onStart("practice")}
            data-tip="Review dates do not change">Practise</button>
          {difficult ? <button type="button" className="button" onClick={() => onStart("difficult")} data-tip="Cards you have missed before. Review dates do not change">
            Practise {difficult} difficult</button> : null}
        </div>
      </div>
      {coming.length ? (
        <p className="today__coming"><span>Coming up</span>
          {coming.map((day) => <span key={day.index}>{day.index === 0 ? "Tomorrow" : day.date.toLocaleDateString(undefined, { weekday: "short" })} <strong>{day.count}</strong></span>)}</p>
      ) : null}
      {activity?.reviews ? (
        <details className="today__past">
          <summary>Review history</summary>
          <p>{activity.reviews} {activity.reviews === 1 ? "review" : "reviews"} in the last twelve weeks
            {activity.recall !== null ? `, ${Math.round(activity.recall * 100)}% of them marked Good or Easy` : ""}
            {activity.streak > 1 ? `. ${activity.streak} days in a row` : ""}.</p>
          <div className="heat" role="img" aria-label="Reviews on each day of the last twelve weeks">
            {weeks.map((week, column) => (
              <span key={column} className="heat__week">
                {week.map((count, row) => (
                  <i key={row} className={count < 0 ? "heat__day heat__day--future" : "heat__day"}
                    style={{ "--level": count > 0 ? 0.25 + 0.75 * (count / busiest) : 0 } as CSSProperties} />
                ))}
              </span>
            ))}
          </div>
        </details>
      ) : null}
    </section>
  );
}

const COUNTS = [8, 12, 20, 30].map((value) => ({ value, label: `${value} cards` }));

function DeckBuilder({ initial, onMade, inDialog = false }: { initial: MakeState; onMade: (deck: Deck) => void; inDialog?: boolean }) {
  const { documents, status } = useAppData();
  const [chosen, setChosen] = useState<string[]>(initial.fromDocument ? [initial.fromDocument] : []);
  const [count, setCount] = useState(12);
  const [progress, setProgress] = useState<{ step: number; steps: number; cards: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const notes = initial.fromNotes ?? [];
  useEffect(() => () => controller.current?.abort(), []);
  const canWrite = Boolean(status?.ollama.reachable && status.chat_model.name);

  const make = async () => {
    controller.current = new AbortController();
    setError(null);
    setProgress({ step: 0, steps: 1, cards: 0 });
    try {
      for await (const event of api.makeDeck({ document_ids: chosen, ...(notes.length ? { note_ids: notes } : {}),
        ...(initial.title ? { title: initial.title } : {}), count }, controller.current.signal)) {
        if (event.type === "created") setProgress({ step: 0, steps: event.steps, cards: 0 });
        if (event.type === "progress") setProgress({ step: event.step ?? 0, steps: event.steps ?? 1, cards: event.cards ?? 0 });
        if (event.type === "done" && event.deck) { onMade(event.deck); return; }
        if (event.type === "error") { setError(event.message); setProgress(null); return; }
      }
    } catch (failure) {
      if (!isAbort(failure)) setError(errorText(failure));
      setProgress(null);
    }
  };

  if (progress) {
    return (
      <div className="making" role="status" aria-live="polite">
        <div className="making__table" aria-hidden="true">{Array.from({ length: Math.min(count, 12) }, (_, index) => (
          <i key={index} className={index < progress.cards ? "making__card making__card--done" : "making__card"}
            style={{ "--i": index, "--r": `${((index * 37) % 11) - 5}deg` } as CSSProperties} />
        ))}</div>
        <p><strong>{progress.cards} {progress.cards === 1 ? "card" : "cards"}</strong> written and checked{progress.steps > 1 ? ` · part ${Math.min(progress.step + 1, progress.steps)} of ${progress.steps}` : ""}</p>
        <button type="button" className="button button--small" onClick={() => { controller.current?.abort(); setProgress(null); }}>Stop</button>
      </div>
    );
  }
  if (!documents.length && !notes.length) {
    return (
      <div className="study-first__empty">
        <span className="deck__stack study-first__art" aria-hidden="true"><i /><i /><i /></span>
        <h2 className="builder__title">Flashcards come from your documents</h2>
        <Link className="button button--primary" to="/library"><Icon name="upload" size={15} />Add PDFs to the library</Link>
      </div>
    );
  }
  return (
    <section className={inDialog ? "builder builder--dialog" : "builder"} aria-label="New deck">
      {!inDialog ? <h2 className="builder__title">{notes.length ? "Flashcards from your notes" : "Make a deck from your documents"}</h2> : null}
      {notes.length ? <p className="builder__note">{notes.length} highlighted {notes.length === 1 ? "passage" : "passages"} included.{documents.length ? " Add documents if you like." : ""}</p> : null}
      <SourcePicker documents={documents} chosen={chosen} onChange={setChosen} label="Documents to study" />
      {documents.length || notes.length ? (
        <div className="builder__bar">
          <Select label="Number of cards" value={count} options={COUNTS} onChange={setCount} className="select--compact" />
          <span className="builder__hint">{!canWrite ? "Needs a chat model in Ollama." : ""}</span>
          <button type="button" className="button button--primary" disabled={!canWrite || (!chosen.length && !notes.length)} onClick={() => void make()}>
            Make {count} cards
          </button>
        </div>
      ) : null}
      {error ? <p className="form-error" role="alert">{error}</p> : null}
    </section>
  );
}

/** One deck: how its cards are spread over the boxes, the cards, and review. */
export function DeckScreen() {
  const { deckId = "" } = useParams<{ deckId: string }>();
  const navigate = useNavigate();
  const { notify, refreshStudy } = useAppData();
  const [deck, setDeck] = useState<Deck | null>(null);
  const [session, setSession] = useState<{ practice: boolean; cards: Card[] } | null>(null);
  const [adding, setAdding] = useState<null[] | null>(null);
  const [filter, setFilter] = useState<"all" | "due" | "difficult" | "new">("all");
  const [renaming, setRenaming] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  const [editing, setEditing] = useState<Card | null>(null);

  const load = useCallback(async () => {
    try { setDeck(await api.deck(deckId)); } catch (error) { notify(errorText(error), "error"); navigate("/study", { replace: true }); }
  }, [deckId, navigate, notify]);
  useEffect(() => { void load(); }, [load]);

  const now = Date.now() / 1000;
  const dueCards = useMemo(() => (deck?.cards ?? []).filter((card) => card.due_at <= now).sort((a, b) => a.due_at - b.due_at), [deck, now]);

  if (!deck) return <div className="screen"><p className="muted-state" role="status" style={{ padding: 28 }}><span className="spinner" aria-hidden="true" />Loading…</p></div>;
  if (session) {
    const items = session.cards.map((card) => ({ deckId: deck.id, deckTitle: deck.title, card }));
    return <Review title={deck.title} practice={session.practice} items={session.practice ? round(items) : items}
      onDone={() => { setSession(null); void load(); void refreshStudy(); }} />;
  }
  const hard = deck.cards.filter((card) => card.lapses > 0);
  const filters = ([["all", "All", deck.cards.length], ["due", "Due", dueCards.length], ["difficult", "Difficult", hard.length],
    ["new", "Not reviewed", deck.cards.filter((card) => !card.reviews).length]] as const).filter(([key, , count]) => key === "all" || count > 0);
  const kept = filters.some(([key]) => key === filter) ? filter : "all";
  const listed = deck.cards.filter((card) => kept === "all" || (kept === "due" ? card.due_at <= now : kept === "difficult" ? card.lapses > 0 : !card.reviews));
  return (
    <div className="screen deck-screen">
      <Header
        back={<button type="button" className="icon-button" aria-label="Back to Study" onClick={() => navigate("/study")}><Icon name="left" /></button>}
        title={renaming !== null ? (
          <input className="draft__title" value={renaming} maxLength={120} aria-label="Deck title" autoFocus onChange={(event) => setRenaming(event.target.value)}
            onBlur={async () => {
              const next = renaming.trim();
              setRenaming(null);
              if (next && next !== deck.title) { try { setDeck(await api.renameDeck(deck.id, next)); } catch (error) { notify(errorText(error), "error"); } }
            }}
            onKeyDown={(event) => { if (event.key === "Enter") event.currentTarget.blur(); if (event.key === "Escape") setRenaming(null); }} />
        ) : <button type="button" className="chat-head__title" onClick={() => setRenaming(deck.title)} data-tip="Rename">{deck.title}</button>}
        meta={`${deck.total} ${deck.total === 1 ? "card" : "cards"}${deck.due ? ` · ${deck.due} due` : ""}${deck.new ? ` · ${deck.new} new` : ""}`}
        actions={<>
          {dueCards.length ? (
            <button type="button" className="button button--primary" onClick={() => setSession({ practice: false, cards: dueCards })}>
              <Icon name="play" size={13} />Review {dueCards.length} due</button>
          ) : null}
          <button type="button" className={dueCards.length ? "button" : "button button--primary"} disabled={!deck.cards.length}
            onClick={() => setSession({ practice: true, cards: [...deck.cards] })} data-tip="Review dates do not change">Practise</button>
          <Menu label="Deck options" items={[
            { label: "Add a card", icon: "plus", onSelect: () => setAdding([null]) },
            ...(hard.length ? [{ label: `Practise ${hard.length} difficult`, icon: "refresh" as const, onSelect: () => setSession({ practice: true, cards: hard }) }] : []),
            { label: "Rename", icon: "pencil", onSelect: () => setRenaming(deck.title) },
            { label: "Delete deck", icon: "trash", danger: true, divider: true, onSelect: () => setRemoving(true) },
          ]} />
        </>}
      />
      <div className="screen__body">
        <div className="screen__inner" style={{ "--content": "900px" } as CSSProperties}>
          {!dueCards.length && deck.next_due ? <p className="deck-screen__next">Nothing due. Next review {whenDue(deck.next_due)}.</p> : null}
          <BoxChart cards={deck.cards} />
          <div className="card-filter">
            {filters.length > 1 ? (
              <div className="card-filter__tabs" role="group" aria-label="Show cards">
                {filters.map(([key, label, count]) => (
                  <button key={key} type="button" aria-pressed={kept === key} onClick={() => setFilter(key)}>{label} <span>{count}</span></button>
                ))}
              </div>
            ) : <span />}
            <button type="button" className="button button--small" onClick={() => setAdding([null])}><Icon name="plus" size={13} />Add card</button>
          </div>
          <ol className="card-list">
            {listed.map((card) => {
              const index = deck.cards.indexOf(card);
              return (
              <li key={card.id} className="card-row">
                <span className="card-row__n">{index + 1}</span>
                <div className="card-row__body">
                  {card.visual ? <CardPicture card={card} size={240} /> : null}
                  <p className="card-row__front">{card.front}</p>
                  <p className="card-row__back">{card.back}</p>
                  {card.document_id ? (
                    <Link className="card-row__source" to={`/documents/${card.document_id}?page=${card.page ?? 1}`}
                      state={{ highlight: { page: card.page ?? 1, rects: card.rects } }}>{card.document_title} · p. {card.page}</Link>
                  ) : card.document_title ? <span className="card-row__source">{card.document_title} · p. {card.page} (removed)</span> : null}
                </div>
                <span className={`card-row__due${card.reviews && card.due_at > now ? "" : " card-row__due--now"}`}>
                  {card.reviews ? (card.due_at <= now ? "Due now" : whenDue(card.due_at)) : "Not reviewed"}
                  {card.lapses ? <small>missed {card.lapses === 1 ? "once" : `${card.lapses} times`}</small> : null}
                </span>
                <Menu label={`Options for card ${index + 1}`} triggerClassName="icon-button icon-button--small" items={[
                  { label: "Edit", icon: "edit", onSelect: () => setEditing(card) },
                  { label: "Delete card", icon: "trash", danger: true, divider: true, onSelect: async () => {
                    try { await api.deleteCard(deck.id, card.id); await load(); } catch (error) { notify(errorText(error), "error"); }
                  } },
                ]} />
              </li>
              );
            })}
          </ol>
        </div>
      </div>
      <CardMaker sources={adding} deckId={deck.id} onClose={() => setAdding(null)} onSaved={() => void load()} />
      <CardEditor card={editing} onClose={() => setEditing(null)} onSave={async (front, back) => {
        if (!editing) return;
        try { await api.editCard(deck.id, editing.id, { front, back }); setEditing(null); await load(); } catch (error) { notify(errorText(error), "error"); }
      }} />
      <Confirm open={removing} title="Delete this deck?" danger confirmLabel="Delete"
        body={<p className="dialog__text">“{deck.title}” and its review history will be deleted. Documents and notes stay.</p>}
        onCancel={() => setRemoving(false)} onConfirm={async () => {
          setRemoving(false);
          try { await api.deleteDeck(deck.id); void refreshStudy(); navigate("/study", { replace: true }); } catch (error) { notify(errorText(error), "error"); }
        }} />
    </div>
  );
}

function CardEditor({ card, onClose, onSave }: { card: Card | null; onClose: () => void; onSave: (front: string, back: string) => void }) {
  const [front, setFront] = useState("");
  const [back, setBack] = useState("");
  useEffect(() => { if (card) { setFront(card.front); setBack(card.back); } }, [card]);
  return (
    <Dialog open={card !== null} title="Edit card" onClose={onClose} actions={<>
      <button type="button" className="button button--ghost" onClick={onClose}>Cancel</button>
      <button type="submit" form="edit-card" className="button button--primary" disabled={!front.trim() || !back.trim()}>Save</button>
    </>}>
      <form id="edit-card" className="form-stack" onSubmit={(event) => { event.preventDefault(); onSave(front.trim(), back.trim()); }}>
        <label className="field"><span className="field__label">Question</span><textarea rows={2} value={front} onChange={(event) => setFront(event.target.value)} /></label>
        <label className="field"><span className="field__label">Answer</span><textarea rows={3} value={back} onChange={(event) => setBack(event.target.value)} /></label>
      </form>
    </Dialog>
  );
}

const BOX_LABELS = ["New", "1 day", "2 days", "4 days", "8 days", "16 days", "32 days", "64 days"];

/** Where the deck's cards are on the way to being known: one segment per box. */
function BoxChart({ cards }: { cards: Card[] }) {
  const boxes = BOX_LABELS.map((_, box) => cards.filter((card) => card.box === box).length);
  if (!cards.length) return null;
  return (
    <figure className="box-chart" aria-label="How often cards come back">
      <p className="box-chart__title">How often cards come back<span>longer means better remembered</span></p>
      <div className="box-chart__bar">
        {boxes.map((count, box) => count ? (
          <span key={box} className={`box-chart__seg box-chart__seg--${box}`} style={{ flexGrow: count }}
            data-tip={`${count} ${count === 1 ? "card" : "cards"}: ${box === 0 ? "not reviewed yet" : `returns every ${BOX_LABELS[box]}`}`} />
        ) : null)}
      </div>
      <figcaption className="box-chart__key">
        {boxes.map((count, box) => count ? <span key={box}><i className={`box-chart__dot box-chart__seg--${box}`} />{BOX_LABELS[box]} <strong>{count}</strong></span> : null)}
      </figcaption>
    </figure>
  );
}

/** The picture a card asks about, rendered from its page. */
function CardPicture({ card, size }: { card: Card; size: number }) {
  const [failed, setFailed] = useState(false);
  const rect = card.rects[0];
  if (!card.document_id || !rect || failed) return <span className="card-picture card-picture--missing">The picture’s document is no longer in the library.</span>;
  return <EngineImage className="card-picture" src={api.cropUrl(card.document_id, card.page ?? 1, rect, size, card.shape ?? undefined)}
    alt={card.quote || `Figure on page ${card.page}`} onError={() => setFailed(true)} />;
}

/** A session: the card turns over to show its answer and where it came from. A practice session
 *  records nothing, so review dates stay as they were. */
function Review({ title, items, practice = false, onDone }: { title: string; items: ReviewItem[]; practice?: boolean; onDone: () => void }) {
  const { notify } = useAppData();
  const [index, setIndex] = useState(0);
  const [shown, setShown] = useState(false);
  const [leaving, setLeaving] = useState<Grade | null>(null);
  const [tally, setTally] = useState<Record<Grade, number>>({ again: 0, hard: 0, good: 0, easy: 0 });
  const [queue, setQueue] = useState(items);
  const item = queue[index];
  const card = item?.card;
  const options = practice ? PRACTICE : GRADES;
  const advance = useRef(0);
  // The summary counts cards by their first answer, not every time one came round.
  const answered = useRef(new Set<string>());

  const next = useCallback(() => {
    window.clearTimeout(advance.current);
    setLeaving(null);
    setShown(false);
    setIndex((current) => current + 1);
  }, []);
  const grade = useCallback(async (value: Grade) => {
    if (!item || leaving) return;
    try {
      const updated = practice ? item.card : await api.review(item.deckId, item.card.id, value);
      if (!answered.current.has(item.card.id)) {
        answered.current.add(item.card.id);
        setTally((current) => ({ ...current, [value]: current[value] + 1 }));
      }
      // A forgotten card comes back at the end of this session.
      if (value === "again") setQueue((current) => [...current, { ...item, card: updated }]);
      setLeaving(value);
      advance.current = window.setTimeout(next, 650);
    } catch (error) { notify(errorText(error), "error"); }
  }, [item, leaving, next, notify, practice]);
  useEffect(() => () => window.clearTimeout(advance.current), []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.target instanceof HTMLElement && ["INPUT", "TEXTAREA", "SELECT"].includes(event.target.tagName)) return;
      if (!card) return;
      if (!shown && (event.key === " " || event.key === "Enter")) { event.preventDefault(); setShown(true); }
      else if (shown && options[Number(event.key) - 1]) { event.preventDefault(); void grade(options[Number(event.key) - 1]?.value ?? "good"); }
      else if (event.key === "Escape") onDone();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [card, shown, grade, onDone, options]);

  const total = queue.length;
  const known = tally.good + tally.easy;
  return (
    <div className="screen review">
      <Header
        back={<button type="button" className="icon-button" aria-label="End review" onClick={onDone}><Icon name="close" /></button>}
        title={title}
        meta={`${card ? `${Math.min(index + 1, total)} of ${total}` : "Done"}${practice ? " · practice, review dates don’t change" : ""}`}
        actions={card && item.deckTitle !== title ? <span className="review__deck">{item.deckTitle}</span> : null}
      />
      <div className="review__progress" aria-hidden="true"><span style={{ transform: `scaleX(${total ? Math.min(index, total) / total : 1})` }} /></div>
      <div className="review__stage">
        {card ? (
          <>
            <div className={`flip${card.visual ? " flip--visual" : ""}${shown ? " flip--shown" : ""}${leaving ? ` flip--leave-${leaving}` : ""}`} key={`${card.id}-${index}`}
              onAnimationEnd={(event) => { if (leaving && event.target === event.currentTarget) next(); }}>
              <button type="button" className="flip__inner" onClick={() => setShown(true)} aria-label={shown ? "Answer shown" : "Show answer"} disabled={shown}>
                <span className="flip__face flip__face--front" aria-hidden={shown}>
                  <span className="flip__label">Question</span>
                  {card.visual ? <CardPicture card={card} size={720} /> : null}
                  <span className="flip__text">{card.front}</span>
                  <span className="flip__hint">Recall it, then turn over <kbd>Space</kbd></span>
                </span>
                <span className="flip__face flip__face--back" aria-live="polite">
                  {shown ? <>
                    <span className="flip__label">Answer</span>
                    <span className="flip__question">{card.front}</span>
                    <span className="flip__text flip__text--answer">{card.back}</span>
                    {card.visual ? <CardPicture card={card} size={720} />
                      : card.quote ? <span className="flip__quote">{markEvidence(card.quote, card.back, true)}</span> : null}
                  </> : null}
                </span>
              </button>
            </div>
            {(card.quote || card.visual) && card.document_id && shown ? (
              <Link className="review__source" to={`/documents/${card.document_id}?page=${card.page ?? 1}`} state={{ highlight: { page: card.page ?? 1, rects: card.rects } }}>
                <Icon name="book" size={13} />{card.document_title} · p. {card.page}</Link>
            ) : null}
            <div className={shown ? "grades grades--on" : "grades"} role="group" aria-label="How well did you know it?">
              {options.map((option, position) => (
                <button key={option.value} type="button" className={`grade grade--${option.value}`} disabled={!shown || leaving !== null}
                  onClick={() => void grade(option.value)}>
                  <strong>{option.label}</strong><span><kbd>{position + 1}</kbd>{practice ? (option.value === "again" ? "again this round" : "") : nextInterval(card.box, option.value)}</span>
                </button>
              ))}
            </div>
          </>
        ) : (
          <div className="review__done">
            <span className="review__done-count">{known}<span>/{known + tally.hard + tally.again}</span></span>
            <h2>{practice ? "recalled in practice" : "known this session"}</h2>
            <p>{practice ? "At the first try. Your review dates are unchanged." : `${tally.hard} hard · ${tally.again} forgotten at first`}</p>
            <button type="button" className="button button--primary" onClick={onDone} autoFocus>Done</button>
          </div>
        )}
      </div>
    </div>
  );
}
