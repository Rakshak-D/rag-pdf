import { EngineImage } from "../EngineImage";
import { engineFetch } from "../engine";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { NoteColor, RegionView } from "../api/types";
import { useAppData } from "../AppData";
import { errorText } from "../format";
import { Dialog } from "../ui/Dialog";
import { Icon } from "../ui/Icon";
import { Menu, type MenuItem } from "../ui/Menu";
import { COLORS } from "./ReaderPanels";
import { useVision } from "./useVision";
import type { DrawMode } from "./RegionLayer";
import type { RegionSelection } from "./regions";

/** What the document says about a selected area: its printed text, caption and image. */
export function useRegionView(documentId: string, selection: RegionSelection | null): RegionView | null {
  const [view, setView] = useState<{ key: string; value: RegionView } | null>(null);
  const key = selection ? `${selection.page}:${selection.rect.join(",")}:${selection.shape?.join(";") ?? ""}` : "";
  const { notify } = useAppData();
  useEffect(() => {
    if (!selection) return undefined;
    let active = true;
    // Wait until the box has settled (it may still be nudged with the arrow keys).
    const timer = window.setTimeout(() => {
      api.region(documentId, selection.page, selection.rect, 1024, selection.shape)
        .then((value) => { if (active) setView({ key, value }); })
        .catch((error: unknown) => { if (active) notify(errorText(error), "error"); });
    }, 200);
    return () => { active = false; window.clearTimeout(timer); };
  }, [documentId, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return view && view.key === key ? view.value : null;
}

/** Put an image on the clipboard. The data is passed as a promise so the browser still treats the
 *  write as part of the click. */
export async function copyImage(url: string): Promise<void> {
  if (typeof ClipboardItem === "undefined" || !navigator.clipboard?.write) throw new Error("clipboard_unavailable");
  const blob = engineFetch(url, { credentials: "same-origin" }).then((response) => {
    if (!response.ok) throw new Error("image_unavailable");
    return response.blob();
  });
  await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
}

interface ToolbarProps {
  documentId: string;
  selection: RegionSelection;
  view: RegionView | null;
  /** The colour of the saved figure for exactly this area, if there is one. */
  savedColor: NoteColor | null;
  onSave: (color: NoteColor) => void;
  onNote: () => void;
  onAsk: () => void;
  onExplain: () => void;
  /** Ask about the printed words only, when no model can see the picture. */
  onAskText: () => void;
  onInspect: () => void;
  onClose: () => void;
  /** Keep this area to ask about together with others. */
  onCollect: () => void;
  /** Replace an irregular outline with its plain rectangle. */
  onRectangle: () => void;
  /** This area is already in the collection. */
  collected: boolean;
  editing: boolean;
  onEditing: (editing: boolean) => void;
  onCard: () => void;
  /** List pictures that look like this one; absent when pictures cannot be searched by their pixels. */
  onSimilar?: (() => void) | undefined;
}

/** The actions for a selected area, beside it (the same bar a text selection gets). */
export function RegionToolbar({ documentId, selection, view, savedColor, onSave, onNote, onAsk, onExplain, onAskText, onInspect, onClose, onCollect, onRectangle, collected, editing, onEditing, onCard, onSimilar }: ToolbarProps) {
  const { notify } = useAppData();
  const vision = useVision(true);
  const bar = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<{ left: number; top: number } | null>(null);

  const position = useCallback(() => {
    const box = document.querySelector<HTMLElement>(`[data-region-selected="${selection.page}"]`);
    const element = bar.current;
    if (!box || !element) { setPlace(null); return; }
    const target = box.getBoundingClientRect();
    const view_ = box.closest(".pdf-view")?.getBoundingClientRect();
    const width = element.offsetWidth;
    const height = element.offsetHeight;
    const top = view_?.top ?? 0;
    const bottom = view_?.bottom ?? window.innerHeight;
    // Scrolled out of sight: hide rather than float over unrelated text.
    if (target.bottom < top || target.top > bottom) { setPlace(null); return; }
    // Clear of the handles, which reach a little outside the box.
    let y = target.top - height - 14;
    if (y < top + 4) y = target.bottom + 14;
    if (y + height > bottom - 4) y = Math.max(top + 4, Math.min(bottom - height - 8, target.bottom - height - 8));
    const x = Math.min(Math.max(8, target.left + target.width / 2 - width / 2), window.innerWidth - width - 8);
    setPlace((current) => (current && current.left === x && current.top === y ? current : { left: x, top: y }));
  }, [selection.page]);

  useLayoutEffect(() => { position(); });
  useEffect(() => {
    let frame = 0;
    const again = () => { window.cancelAnimationFrame(frame); frame = window.requestAnimationFrame(position); };
    window.addEventListener("scroll", again, true);
    window.addEventListener("resize", again);
    // The page is re-drawn after zooming or opening a panel; follow the box once it has moved.
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(again) : null;
    const pages = document.querySelector(".pdf-view__pages");
    if (pages) observer?.observe(pages);
    return () => { window.removeEventListener("scroll", again, true); window.removeEventListener("resize", again); observer?.disconnect(); window.cancelAnimationFrame(frame); };
  }, [position]);

  const cannotSee = vision !== null && vision.model === null;
  const looker = vision?.models.some((item) => item.name === vision.model && item.reads_images === true)
    ? vision.model?.replace(/:latest$/, "") : undefined;
  const words = Boolean(view && (view.text || view.caption));
  const act = async (run: () => Promise<void>, done: string, failed: string) => {
    try { await run(); notify(done); } catch { notify(failed, "error"); }
  };

  const saveItems: MenuItem[] = [
    ...COLORS.map((color) => ({ label: `Save to Notebook, ${color.label.toLowerCase()}`, checked: savedColor === color.value, onSelect: () => onSave(color.value) })),
    { label: "Add a note", icon: "note", onSelect: onNote },
    { label: "Make a flashcard", icon: "cards", onSelect: onCard },
  ];
  const moreItems: MenuItem[] = [
    ...(onSimilar ? [{ label: "Find similar pictures", icon: "search" as const, onSelect: onSimilar }] : []),
    { label: "Enlarge", icon: "expand", onSelect: onInspect },
    { label: "Copy image", icon: "copy", onSelect: () => void act(() => copyImage(api.cropUrl(documentId, selection.page, selection.rect, 1600, selection.shape)),
      "Image copied.", "This browser did not allow copying the image.") },
    ...(view?.text ? [{ label: "Copy its text", icon: "text" as const,
      onSelect: () => void act(() => navigator.clipboard.writeText(view.text), "Text copied.", "Copying is blocked in this browser.") }] : []),
    ...(selection.shape ? [{ label: "Use the whole rectangle", icon: "crop" as const, onSelect: onRectangle }] : []),
  ];

  return (
    <div ref={bar} className="selection-bar region-bar" role="toolbar" aria-label="Selected area"
      style={place ? { left: place.left, top: place.top } : { left: 0, top: 0, visibility: "hidden" }}
      onMouseDown={(event) => event.preventDefault()}
      onKeyDown={(event) => { if (event.key === "Escape") onClose(); }}>
      {editing ? (
        <button type="button" className="selection-bar__action selection-bar__action--done" onClick={() => onEditing(false)}><Icon name="check" size={15} />Done</button>
      ) : null}
      {cannotSee ? (
        <button type="button" className="selection-bar__action" onClick={onAskText} disabled={!words} aria-label="Ask about its text"
          data-tip={words ? "No installed model can see pictures: only the printed words are sent" : "No installed model can see pictures"}>
          <Icon name="text" size={15} />Ask about its text
        </button>
      ) : (
        <>
          <button type="button" className="selection-bar__action" onClick={onAsk} aria-label="Ask" data-tip={looker ? `${looker} looks at it` : undefined}>
            <Icon name="chat" size={15} />Ask</button>
          <button type="button" className="selection-bar__action" onClick={onExplain} aria-label="Explain" data-tip={looker ? `${looker} looks at it` : undefined}>
            <Icon name="bulb" size={15} />Explain</button>
        </>
      )}
      <button type="button" className="selection-bar__action" onClick={onCollect} aria-pressed={collected}
        aria-label={collected ? "Remove from collection" : "Add to collection"} data-tip={collected ? "In the collection: click to remove" : "Collect (Ctrl + click)"}>
        <Icon name={collected ? "check" : "plus"} size={15} />{collected ? "Collected" : "Collect"}</button>
      <span className="selection-bar__divider" aria-hidden="true" />
      {!editing ? (
        <button type="button" className="icon-button icon-button--small" onClick={() => onEditing(true)} aria-label="Adjust area" data-tip="Adjust (E)">
          <Icon name="crop" size={15} /></button>
      ) : null}
      <Menu label="Save" triggerClassName={savedColor ? `icon-button icon-button--small region-bar__saved region-bar__saved--${savedColor}` : "icon-button icon-button--small"}
        trigger={<Icon name="bookmark" size={15} />} tip={savedColor ? "Saved to Notebook" : "Save"} items={saveItems} />
      <Menu label="More actions" triggerClassName="icon-button icon-button--small" trigger={<Icon name="more" size={15} />} tip="More" items={moreItems} />
      <button type="button" className="icon-button icon-button--small" onClick={onClose} aria-label="Clear selection" data-tip="Close (Esc)">
        <Icon name="close" size={14} /></button>
    </div>
  );
}

/** While drawing: a rectangle, or an outline traced round an irregular picture. */
export function DrawModeBar({ mode, onMode, onCancel }: { mode: DrawMode; onMode: (mode: DrawMode) => void; onCancel: () => void }) {
  return (
    <div className="draw-bar" role="toolbar" aria-label="Select an area">
      <div className="toggle" role="group" aria-label="Shape">
        {(["box", "free"] as DrawMode[]).map((value) => (
          <button key={value} type="button" className={mode === value ? "toggle__item toggle__item--on" : "toggle__item"} aria-pressed={mode === value}
            onClick={() => onMode(value)}><Icon name={value === "box" ? "crop" : "edit"} size={14} /><span>{value === "box" ? "Rectangle" : "Freeform"}</span></button>
        ))}
      </div>
      <button type="button" className="icon-button icon-button--small" onClick={onCancel} aria-label="Stop selecting" data-tip="Cancel (Esc)">
        <Icon name="close" size={14} /></button>
    </div>
  );
}

/** A selected area, enlarged. It is rendered from the PDF again at a higher resolution. */
export function RegionDialog({ documentId, title, selection, caption, onClose }: {
  documentId: string; title: string; selection: RegionSelection | null; caption: string; onClose: () => void;
}) {
  const [actual, setActual] = useState(false);
  useEffect(() => { setActual(false); }, [selection]);
  return (
    <Dialog open={selection !== null} title={selection ? `${title} · page ${selection.page}` : ""} size="large" onClose={onClose}
      actions={<>
        <button type="button" className="button button--ghost" aria-pressed={actual} onClick={() => setActual((value) => !value)}>
          {actual ? "Fit" : "Full size"}</button>
        <button type="button" className="button button--primary" onClick={onClose}>Done</button>
      </>}>
      {selection ? (
        <figure className="region-view">
          <div className={actual ? "region-view__frame region-view__frame--actual" : "region-view__frame"} tabIndex={0}>
            <EngineImage src={api.cropUrl(documentId, selection.page, selection.rect, 1600, selection.shape)} alt={caption || `The selected area of page ${selection.page}`} />
          </div>
          {caption ? <figcaption>{caption}</figcaption> : null}
        </figure>
      ) : null}
    </Dialog>
  );
}
