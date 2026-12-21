import { EngineImage } from "../EngineImage";
import { useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import { Link } from "react-router-dom";
import type { LibraryDocument, Source } from "../api/types";
import { api } from "../api/client";
import { useAppData } from "../AppData";
import { errorText } from "../format";
import { Icon } from "../ui/Icon";
import { PdfView } from "../viewer/LazyPdfView";
import { flyBack, flyIn } from "./flight";
import type { PdfViewHandle } from "../viewer/PdfView";

interface SourcePanelProps {
  source: Source;
  sources: Source[];
  documents: LibraryDocument[];
  onSelect: (source: Source) => void;
  onClose: () => void;
}

const ZOOMS = [1, 1.25, 1.5, 2, 2.5, 3];
const WIDTH_KEY = "rag-pdf.source.width";
const EXCERPT_KEY = "rag-pdf.source.excerpt";
const MIN_WIDTH = 360;

function remembered(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}
function remember(key: string, value: string): void {
  try { window.localStorage.setItem(key, value); } catch { /* a preference only */ }
}

/** One source beside the conversation. The original page comes first and fills the panel; the
 *  excerpt sits under it, folded to two lines until it is wanted. */
export function SourcePanel({ source, sources, documents, onSelect, onClose }: SourcePanelProps) {
  const panel = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const badge = useRef<HTMLSpanElement>(null);
  const view_ = useRef<PdfViewHandle>(null);
  const opener = useRef<Element | null>(null);
  useEffect(() => {
    opener.current = document.activeElement;
    heading.current?.focus();
    return () => {
      // Return focus to the citation or source button that opened the panel.
      if (opener.current instanceof HTMLElement && opener.current.isConnected) opener.current.focus();
    };
  }, []);

  useEffect(() => { flyIn(badge.current, source.n); }, [source.n]);
  const closeWithFlight = () => { flyBack(badge.current, source.n); onClose(); };

  const exists = documents.some((doc) => doc.id === source.document_id);
  const { notify } = useAppData();
  const zoomTimer = useRef<number | undefined>(undefined);
  const endDrag = useRef<(() => void) | null>(null);
  useEffect(() => () => { endDrag.current?.(); }, []);
  const [saved, setSaved] = useState<Set<string>>(() => new Set());
  const pending = useRef(new Set<string>());
  const [range, setRange] = useState({ actual: MIN_WIDTH, max: MIN_WIDTH });
  useEffect(() => {
    const element = panel.current;
    const parent = element?.parentElement;
    if (!element || !parent || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setRange({
      actual: element.offsetWidth, max: Math.max(MIN_WIDTH, parent.clientWidth - 380),
    }));
    observer.observe(parent);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  // A cited passage opens focused on itself; a picture opens whole. The reader's choice is kept as sources change.
  const [view, setView] = useState<"passage" | "page" | "width">(source.kind === "figure" ? "page" : "passage");
  const [custom, setCustom] = useState(1);
  const [passageZoom, setPassageZoom] = useState(1.5);
  const fit: "page" | "width" = view === "page" ? "page" : "width";
  const zoom = view === "passage" ? passageZoom : custom;
  const [expanded, setExpanded] = useState(() => remembered(EXCERPT_KEY) === "open");
  const [width, setWidth] = useState<number | null>(() => Number(remembered(WIDTH_KEY)) || null);
  const key = JSON.stringify([source.document_id, source.page, source.rects, source.shape, source.kind, source.text]);
  const isFigure = source.kind === "figure";
  useEffect(() => {
    setCustom(1);
    setPassageZoom(1.5);
  }, [source.n, source.document_id, source.page]);
  // Passage view: size the page so the evidence itself fills the panel, then settle it in view. The size comes
  // from the passage's own coordinates and the page width, so it is right for any page and needs no measuring.
  useEffect(() => {
    window.clearTimeout(zoomTimer.current);
    if (view !== "passage" || isFigure || !source.rects[0]) return undefined;
    let tries = 0;
    const settle = () => {
      const host = panel.current?.querySelector<HTMLElement>(".pdf-view");
      const page = view_.current?.pageWidth() ?? 0;
      if (!host || !page) { if (++tries < 50) zoomTimer.current = window.setTimeout(settle, 100); return; }
      const left = Math.min(...source.rects.map((rect) => Math.min(rect[0] ?? 0, rect[2] ?? 0)));
      const right = Math.max(...source.rects.map((rect) => Math.max(rect[0] ?? 0, rect[2] ?? 0)));
      const room = host.clientWidth - 56;
      const available = Math.max(80, host.clientWidth - 36);
      const next = Math.min(3, Math.max(1, Math.round(((room * page) / (available * Math.max(24, right - left))) * 20) / 20));
      setPassageZoom(next);
      // Wait for the page to take its new size, then bring the passage into view, left edge at the margin.
      let waited = 0;
      const arrive = () => {
        const sheet = panel.current?.querySelector<HTMLElement>(".pdf-page");
        const boxes = [...(panel.current?.querySelectorAll<HTMLElement>(".pdf-page__highlight") ?? [])];
        const grown = sheet && Math.abs(sheet.offsetWidth - available * next) < 12;
        if ((!grown || !boxes.length) && (waited += 80) < 2000) { zoomTimer.current = window.setTimeout(arrive, 80); return; }
        view_.current?.scrollToRect(source.page, source.rects[0] as number[], "instant");
        const edge = Math.min(...boxes.map((box) => box.getBoundingClientRect().left)) - host.getBoundingClientRect().left + host.scrollLeft;
        if (Number.isFinite(edge)) host.scrollLeft = Math.max(0, edge - 28);
      };
      zoomTimer.current = window.setTimeout(arrive, 80);
    };
    zoomTimer.current = window.setTimeout(settle, 120);
    return () => window.clearTimeout(zoomTimer.current);
  }, [source.n, source.document_id, source.page, view]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => window.clearTimeout(zoomTimer.current), []);

  const copySource = async () => {
    try {
      await navigator.clipboard.writeText(`${source.text.trim()}\n\n${source.document_title}, p. ${source.page}`);
      notify("Copied with page reference.");
    } catch { notify("Clipboard access is blocked.", "error"); }
  };

  const save = async () => {
    if (pending.current.has(key) || saved.has(key)) return;
    pending.current.add(key);
    try {
      await api.createNote(isFigure
        ? { kind: "figure", document_id: source.document_id, page: source.page, rects: source.rects.slice(0, 1), color: "blue",
          ...(source.shape ? { shape: source.shape } : {}) }
        : { kind: "passage", document_id: source.document_id, page: source.page, rects: source.rects, quote: source.text, color: "blue" });
      setSaved(current => new Set(current).add(key));
      notify(isFigure ? "Figure saved to your notebook." : "Passage saved to your notebook.");
    } catch (error) { notify(errorText(error), "error"); }
    finally { pending.current.delete(key); }
  };
  const position = sources.findIndex((item) => item.n === source.n);
  const step = (by: number) => { const next = sources[position + by]; if (next) onSelect(next); };
  // A searched passage is outlined differently from a cited one, so it is never mistaken for evidence.
  const highlight = useMemo(() => ({ page: source.page, rects: source.rects, quote: source.text, figure: isFigure, shape: source.shape, searched: !source.cited,
    lens: !isFigure && source.cited }),
    [source.page, source.rects, isFigure, source.shape, source.cited]);

  const resize = (value: number) => {
    const room = panel.current?.parentElement?.clientWidth ?? window.innerWidth;
    const next = Math.round(Math.min(Math.max(value, MIN_WIDTH), Math.max(MIN_WIDTH, room - 380)));
    setWidth(next);
    remember(WIDTH_KEY, String(next));
  };
  const startResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    const right = panel.current?.getBoundingClientRect().right ?? window.innerWidth;
    event.preventDefault();
    const move = (next: PointerEvent) => resize(right - next.clientX);
    const stop = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", stop); window.removeEventListener("pointercancel", stop); };
    endDrag.current?.();
    endDrag.current = stop;
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
  };
  const resizeKey = (event: ReactKeyboardEvent) => {
    if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      resize(event.key === "Home" ? MIN_WIDTH : range.max);
      return;
    }
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    resize((panel.current?.offsetWidth ?? MIN_WIDTH) + (event.key === "ArrowLeft" ? 40 : -40));
  };

  const zoomIndex = Math.max(0, ZOOMS.indexOf(zoom));
  const zoomTo = (value: number) => { setCustom(value); if (view === "passage") setView("width"); };

  return (
    <aside ref={panel} className="source-panel" aria-labelledby="source-panel-title"
      style={width ? ({ "--source-width": `${width}px` } as CSSProperties) : undefined}
      onKeyDown={(event) => { if (event.key === "Escape") closeWithFlight(); }}>
      <div className="source-panel__resize" role="separator" aria-orientation="vertical" aria-label="Resize the source panel" tabIndex={0}
        aria-valuenow={range.actual} aria-valuemin={MIN_WIDTH} aria-valuemax={range.max} onPointerDown={startResize} onKeyDown={resizeKey} />
      <header className="source-panel__header">
        <div className="source-panel__heading">
          <h2 id="source-panel-title" ref={heading} tabIndex={-1} onKeyDown={(event) => {
            if (event.key === "ArrowLeft") step(-1);
            if (event.key === "ArrowRight") step(1);
          }}>
            <span className="source__n" ref={badge}>{source.n}</span>
            <span className="source-panel__title">{source.document_title}</span>
          </h2>
          <p className="source-panel__meta">Page {source.page}{source.supporting ? (source.cited ? " · similar to your selection by its pixels" : " · related picture, not examined by a model")
            : source.cited ? " · cited in the answer"
            : isFigure && source.viewed ? " · shown to the model, not cited" : isFigure ? " · shown, not examined" : " · searched, not cited"}</p>
        </div>
        <div className="source-panel__tools">
          <button type="button" className="icon-button" disabled={position <= 0} aria-label="Previous source" onClick={() => step(-1)}><Icon name="left" /></button>
          <button type="button" className="icon-button" disabled={position < 0 || position >= sources.length - 1} aria-label="Next source" onClick={() => step(1)}><Icon name="right" /></button>
          <button type="button" className="icon-button" onClick={closeWithFlight} aria-label="Close source"><Icon name="close" /></button>
        </div>
      </header>
      {exists ? (
        <>
          <div className="source-panel__bar" role="toolbar" aria-label="Page view">
            <div className="toggle" role="group" aria-label="Fit">
              {(source.kind === "figure" ? (["page", "width"] as const) : (["passage", "page", "width"] as const)).map((value) => (
                <button key={value} type="button" className={view === value && (value === "passage" || custom === 1) ? "toggle__item toggle__item--on" : "toggle__item"}
                  aria-pressed={view === value && (value === "passage" || custom === 1)}
                  onClick={() => { setView(value); setCustom(1); }}>{value === "passage" ? "Passage" : value === "page" ? "Page" : "Width"}</button>
              ))}
            </div>
            <button type="button" className="icon-button icon-button--small" aria-label="Zoom out" disabled={zoomIndex <= 0} onClick={() => zoomTo(ZOOMS[Math.max(0, zoomIndex - 1)] ?? 1)}><Icon name="zoomOut" size={15} /></button>
            <button type="button" className="icon-button icon-button--small" aria-label="Zoom in" disabled={zoomIndex >= ZOOMS.length - 1} onClick={() => zoomTo(ZOOMS[zoomIndex + 1] ?? zoom)}><Icon name="zoomIn" size={15} /></button>
            <span className="source-panel__spacer" />
            <button type="button" className="icon-button icon-button--small" onClick={() => void save()} disabled={saved.has(key)}
              aria-label={saved.has(key) ? "Saved" : isFigure ? "Save figure" : "Save passage"} data-tip={saved.has(key) ? "Saved" : "Save to Notebook"}>
              <Icon name={saved.has(key) ? "check" : "bookmark"} size={15} />
            </button>
            <Link className="link-button source-panel__open" to={`/documents/${source.document_id}?page=${source.page}`}
              state={{ highlight: { page: source.page, rects: source.rects, quote: source.text, figure: isFigure, shape: source.shape } }}>
              Open full document <Icon name="external" size={14} />
            </Link>
          </div>
          <div className="source-panel__pdf">
            <PdfView ref={view_} key={source.document_id} url={api.fileUrl(source.document_id)} zoom={zoom} fit={fit} highlight={highlight}
              initialPage={source.page} label={`${source.document_title}, page ${source.page}`} />
          </div>
        </>
      ) : (
        <p className="source-panel__missing">This document has been removed from the library, so the original page can no longer be shown.</p>
      )}
      <section className={expanded || !exists ? "source-panel__excerpt source-panel__excerpt--open" : "source-panel__excerpt"} aria-label={isFigure ? "Caption" : "Excerpt"}>
        <div className="source-panel__excerpt-actions">
          <button type="button" className="source-panel__excerpt-toggle" aria-expanded={expanded || !exists} disabled={!exists}
            onClick={() => setExpanded((value) => { remember(EXCERPT_KEY, value ? "closed" : "open"); return !value; })}>
            <span>{isFigure ? "Figure" : "Passage"}</span><Icon name="down" size={12} />
          </button>
          {!isFigure && <button type="button" className="link-button" onClick={() => void copySource()}>Copy with reference</button>}
        </div>
        {isFigure && source.rects[0] ? (
          <figure className="source-panel__figure">
            {exists && expanded ? <EngineImage src={api.cropUrl(source.document_id, source.page, source.rects[0], 960, source.shape)} alt={source.text} /> : null}
            <figcaption>{source.text}</figcaption>
            {source.observation && exists && expanded ? <p className="source-panel__seen"><span>Seen by the vision model</span>{source.observation}</p> : null}
          </figure>
        ) : <blockquote className="source-panel__quote">{source.text}</blockquote>}
      </section>
    </aside>
  );
}
