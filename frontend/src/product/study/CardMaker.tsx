import { hosted } from "../engine";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { DeckSummary, Quote } from "../api/types";
import { useAppData } from "../AppData";
import { FigureCrop } from "../collect/Evidence";
import { errorText } from "../format";
import { Dialog } from "../ui/Dialog";
import { Select } from "../ui/Select";

const NEW_DECK = "";
const DECK_KEY = "rag-pdf.cards.deck";

/** What a card starts with: a picture is the question, a passage is the answer. The reader writes the rest. */
function draftFor(source: Quote | null): { front: string; back: string } {
  if (!source) return { front: "", back: "" };
  if (source.kind === "figure") return { front: "What does this figure show?", back: source.text };
  return { front: "", back: source.text.slice(0, 1000) };
}

function remembered(): string {
  try { return hosted ? NEW_DECK : localStorage.getItem(DECK_KEY) ?? NEW_DECK; } catch { return NEW_DECK; }
}

/** Write cards by hand, one per selection. ``sources`` is null while closed; a null source is a blank card. */
export function CardMaker({ sources, deckId, onClose, onSaved }: {
  sources: Array<Quote | null> | null;
  /** Add to this deck without asking which. */
  deckId?: string;
  onClose: () => void;
  onSaved?: () => void;
}) {
  const { documents, notify, refreshStudy } = useAppData();
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  const [deck, setDeck] = useState(NEW_DECK);
  const [name, setName] = useState("");
  const [index, setIndex] = useState(0);
  const [front, setFront] = useState("");
  const [back, setBack] = useState("");
  const [busy, setBusy] = useState(false);
  const open = sources !== null && sources.length > 0;
  const source = sources?.[index] ?? null;
  const title = source ? documents.find((item) => item.id === source.document_id)?.title ?? "" : "";

  useEffect(() => {
    if (!open) return;
    setIndex(0);
    const first = sources?.[0] ?? null;
    const draft = draftFor(first);
    setFront(draft.front);
    setBack(draft.back);
    setName(documents.find((item) => item.id === first?.document_id)?.title.slice(0, 120) ?? "My cards");
    if (deckId) { setDeck(deckId); return; }
    api.decks().then((value) => {
      setDecks(value.decks);
      const last = remembered();
      setDeck(value.decks.some((item) => item.id === last) ? last : NEW_DECK);
    }).catch(() => setDecks([]));
    // The dialog is filled once each time it opens.
  }, [sources]); // eslint-disable-line react-hooks/exhaustive-deps

  // A picture chosen before its caption was read: fetch it, without overwriting anything typed.
  useEffect(() => {
    if (!source || source.kind !== "figure" || source.text) return undefined;
    let current = true;
    api.region(source.document_id, source.page, source.rects[0] ?? [], 192, source.shape)
      .then((found) => { if (current && found.caption) setBack((typed) => typed || found.caption); })
      .catch(() => undefined);
    return () => { current = false; };
  }, [source]);

  const total = sources?.length ?? 0;
  const step = (savedDeck: string | null) => {
    const next = index + 1;
    if (next >= total) { onClose(); return; }
    if (savedDeck) setDeck(savedDeck);
    setIndex(next);
    const draft = draftFor(sources?.[next] ?? null);
    setFront(draft.front);
    setBack(draft.back);
  };
  const save = async () => {
    setBusy(true);
    try {
      const saved = await api.addCard({
        front: front.trim(), back: back.trim(),
        ...(deck === NEW_DECK ? { deck_title: name.trim() } : { deck_id: deck }),
        ...(source ? { document_id: source.document_id, page: source.page, rects: source.rects.slice(0, source.kind === "figure" ? 1 : 64),
          ...(source.kind === "figure" ? { visual: true, ...(source.shape ? { shape: source.shape } : {}) } : { quote: source.text }) } : {}),
      });
      try { if (!hosted) localStorage.setItem(DECK_KEY, saved.deck_id); } catch { /* only a convenience */ }
      if (deck === NEW_DECK) setDecks((current) => [{ id: saved.deck_id, title: name.trim() } as DeckSummary, ...current]);
      notify(index + 1 < total ? "Card saved." : total > 1 ? "Cards saved. They are in Study." : "Card saved. It is in Study.");
      void refreshStudy();
      onSaved?.();
      step(saved.deck_id);
    } catch (error) { notify(errorText(error), "error"); }
    finally { setBusy(false); }
  };
  const ready = Boolean(front.trim() && back.trim() && (deck !== NEW_DECK || name.trim()));

  return (
    <Dialog open={open} title={total > 1 ? `New flashcard ${index + 1} of ${total}` : "New flashcard"} onClose={onClose} actions={<>
      {total > 1 ? <button type="button" className="button button--ghost" onClick={() => step(null)}>Skip</button>
        : <button type="button" className="button button--ghost" onClick={onClose}>Cancel</button>}
      <button type="submit" form="card-maker" className="button button--primary" disabled={!ready || busy}>{index + 1 < total ? "Save and next" : "Save card"}</button>
    </>}>
      <form id="card-maker" className="form-stack card-maker" onSubmit={(event) => { event.preventDefault(); if (ready && !busy) void save(); }}>
        {source ? (
          <figure className="card-maker__source">
            {source.kind === "figure" ? <FigureCrop quote={source} size={640} /> : null}
            <figcaption>{title ? `${title} · ` : ""}p. {source.page}</figcaption>
          </figure>
        ) : null}
        <label className="field"><span className="field__label">Question</span>
          <textarea rows={2} value={front} maxLength={1000} onChange={(event) => setFront(event.target.value)} /></label>
        <label className="field"><span className="field__label">Answer</span>
          <textarea rows={3} value={back} maxLength={1000} onChange={(event) => setBack(event.target.value)} /></label>
        {deckId ? null : (
          <div className="card-maker__deck">
            <div className="field"><span className="field__label">Deck</span>
              <Select label="Deck" value={deck} onChange={setDeck}
                options={[{ value: NEW_DECK, label: "New deck" }, ...decks.map((item) => ({ value: item.id, label: item.title }))]} /></div>
            {deck === NEW_DECK ? <label className="field"><span className="field__label">Deck name</span>
              <input value={name} maxLength={120} onChange={(event) => setName(event.target.value)} /></label> : null}
          </div>
        )}
      </form>
    </Dialog>
  );
}
