import { EngineImage } from "../EngineImage";
import { useRef, useState } from "react";
import { api } from "../api/client";
import type { Quote } from "../api/types";
import { useAppData } from "../AppData";
import { errorText } from "../format";
import { Icon } from "../ui/Icon";
import { Popover } from "../ui/Popover";
import { CardMaker } from "../study/CardMaker";
import { clearCollection, uncollect, useCollection, type Collected } from "./store";

/** The picture of a selected area, rendered from the PDF. Hidden if its document has been removed. */
export function FigureCrop({ quote, size = 320 }: { quote: Quote; size?: number }) {
  const [failed, setFailed] = useState(false);
  const rect = quote.rects[0];
  if (failed || !rect) return null;
  return <EngineImage className="quote-figure" src={api.cropUrl(quote.document_id, quote.page, rect, size, quote.shape)} alt="" loading="lazy"
    onError={() => setFailed(true)} />;
}

/** Several selections, numbered in the order they were chosen (the numbers the answer cites). */
export function EvidenceList({ items, titleOf, onRemove, onOpen, className = "evidence-list" }: {
  items: Quote[];
  titleOf: (documentId: string) => string;
  onRemove?: ((index: number) => void) | undefined;
  onOpen?: ((quote: Quote) => void) | undefined;
  className?: string;
}) {
  return (
    <ol className={className} aria-label="Selections">
      {items.map((item, index) => {
        const where = `${titleOf(item.document_id) || "Document"}, page ${item.page}`;
        const body = (
          <>
            <span className="evidence-item__n">{index + 1}</span>
            {item.kind === "figure" ? <FigureCrop quote={item} size={192} /> : <span className="evidence-item__text">{item.text}</span>}
            <span className="evidence-item__where">{where}</span>
          </>
        );
        return (
          <li key={`${item.document_id}-${item.page}-${index}-${item.rects[0]?.join(",") ?? ""}`} className={`evidence-item evidence-item--${item.kind ?? "text"}`}>
            {onOpen ? (
              <button type="button" className="evidence-item__open" onClick={() => onOpen(item)}
                aria-label={`Selection ${index + 1}: ${item.kind === "figure" ? "picture" : "passage"} from ${where}`}>{body}</button>
            ) : <div className="evidence-item__open">{body}</div>}
            {onRemove ? (
              <button type="button" className="evidence-item__remove" onClick={() => onRemove(index)} aria-label={`Remove selection ${index + 1}`}>
                <Icon name="close" size={11} />
              </button>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}

/** Save each selection to the Notebook, as the passage or figure it is. */
export async function saveSelections(items: Quote[]): Promise<number> {
  let saved = 0;
  for (const item of items) {
    await api.createNote(item.kind === "figure"
      ? { kind: "figure", document_id: item.document_id, page: item.page, rects: item.rects.slice(0, 1), color: "yellow",
        ...(item.shape ? { shape: item.shape } : {}) }
      : { kind: "passage", document_id: item.document_id, page: item.page, rects: item.rects, quote: item.text, color: "yellow" });
    saved += 1;
  }
  return saved;
}

/** What has been collected so far, wherever the reader is: review it, then ask about it or keep it. */
export function CollectionTray({ onAsk, onOpen, className = "" }: {
  onAsk: (items: Collected[], question?: string) => void;
  onOpen?: ((quote: Quote) => void) | undefined;
  className?: string;
}) {
  const items = useCollection();
  const { documents, notify } = useAppData();
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cards, setCards] = useState<Quote[] | null>(null);
  if (!items.length) return null;
  const titleOf = (id: string) => documents.find((doc) => doc.id === id)?.title ?? items.find((item) => item.document_id === id)?.title ?? "";
  const pictures = items.filter((item) => item.kind === "figure").length;
  const label = `${items.length} collected`;
  const use = (question?: string) => { setOpen(false); onAsk(items, question); clearCollection(); };
  return (
    <div className={`collection ${className}`} role="region" aria-label="Collected selections">
      <button ref={anchor} type="button" className="collection__review" aria-expanded={open} aria-haspopup="dialog" aria-label={`Review ${label}`}
        onClick={() => setOpen((value) => !value)}>
        <span key={items.length} className="collection__count">{items.length}</span><span>collected</span><Icon name="down" size={12} />
      </button>
      <span className="selection-bar__divider" aria-hidden="true" />
      <button type="button" className="selection-bar__action" onClick={() => use()}><Icon name="chat" size={15} />Ask</button>
      {pictures >= 2 ? (
        <button type="button" className="selection-bar__action" onClick={() => use(pictures === items.length ? "Compare these figures." : "Compare these.")}>
          <Icon name="table" size={15} />Compare</button>
      ) : null}
      <button type="button" className="icon-button icon-button--small" aria-label="Make flashcards" data-tip="Make flashcards"
        onClick={() => { setOpen(false); setCards(items); }}><Icon name="cards" size={15} /></button>
      <button type="button" className="icon-button icon-button--small" disabled={busy} aria-label="Save all to Notebook" data-tip="Save all to Notebook"
        onClick={async () => {
          setBusy(true);
          try { const saved = await saveSelections(items); notify(`Saved ${saved} to your notebook.`); }
          catch (error) { notify(errorText(error), "error"); }
          finally { setBusy(false); }
        }}><Icon name="bookmark" size={15} /></button>
      <button type="button" className="icon-button icon-button--small" onClick={() => { setOpen(false); clearCollection(); }}
        aria-label="Clear collection" data-tip="Clear"><Icon name="close" size={14} /></button>
      <Popover anchor={anchor} open={open} onClose={(restore) => { setOpen(false); if (restore) anchor.current?.focus(); }}
        className="collection__panel" placement="above" surface={{ role: "dialog", "aria-label": label }}>
        <EvidenceList items={items} titleOf={titleOf} className="evidence-list evidence-list--review"
          onRemove={(index) => { const item = items[index]; if (item) uncollect(item.key); if (items.length <= 1) setOpen(false); }}
          onOpen={onOpen ? (quote) => { setOpen(false); onOpen(quote); } : undefined} />
      </Popover>
      <CardMaker sources={cards} onClose={() => setCards(null)} />
    </div>
  );
}
