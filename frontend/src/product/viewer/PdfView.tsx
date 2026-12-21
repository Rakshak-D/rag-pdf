import { engineFetch } from "../engine";
import { forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import {
  AnnotationMode,
  GlobalWorkerOptions,
  TextLayer,
  getDocument,
  type PDFDocumentLoadingTask,
  type PDFDocumentProxy,
  type PDFPageProxy,
  type RenderTask,
} from "pdfjs-dist";
import { RegionLayer, track, type DrawMode, type Selected } from "./RegionLayer";
import { boundsOf, boundsOfPdf, boxBetween, MIN_REGION_PX, pdfRectFromBox, pdfShapeFromPoints, smallestAt, within, type PageRegion, type RegionSelection } from "./regions";
import { bindTextSelection } from "./textSelection";
import { anchorAt, pageAt, readingLine, type Anchor } from "./readingPosition";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

GlobalWorkerOptions.workerSrc = workerUrl;

export interface Highlight {
  quote?: string | undefined;
  page: number;
  rects: number[][];
  /** The evidence is a picture: outline it instead of washing over it. */
  figure?: boolean;
  /** An irregular picture's outline, in PDF space. */
  shape?: number[][] | undefined;
  /** Searched but not cited: marked differently from evidence. */
  searched?: boolean;
  /** Quietly dim the rest of the page so the passage stands out (a cited passage in the source panel). */
  lens?: boolean;
}

export interface ReadingSpot { page: number; fraction: number }
export interface PdfViewHandle {
  spot: () => ReadingSpot | null;
  restore: (spot: ReadingSpot) => void;
  scrollToPage: (page: number, behavior?: ScrollBehavior) => void;
  /** Scroll so a PDF-space rectangle on `page` sits in the upper third of the view. */
  scrollToRect: (page: number, rect: number[] | undefined, behavior?: ScrollBehavior) => void;
  /** Go to an outline entry or a page: it stays the current place until the reader scrolls. */
  jumpTo: (anchor: Anchor) => void;
  /** Width of a page in PDF points (the first page's), or 0 before the document has loaded. */
  pageWidth: () => number;
}

/** A saved highlight drawn on its page. */
export interface Mark {
  id: string;
  page: number;
  rects: number[][];
  color: string;
  active?: boolean;
  /** A saved figure: drawn as an outline, so the picture stays readable. */
  figure?: boolean;
  shape?: number[][] | undefined;
}

/** A selection waiting in the collection, shown on its page with its number. */
export interface CollectedMark {
  key: string;
  n: number;
  page: number;
  rects: number[][];
  figure: boolean;
  shape?: number[][] | undefined;
}

/** Selecting pictures and areas of the page (the reader only). */
export interface RegionControls {
  /** Drawing mode: the next drag selects an area. */
  drawing: DrawMode | false;
  /** Add an area to the collection, or take it out if it is already there (Ctrl or Cmd + click). */
  onCollect: (selection: RegionSelection) => void;
  onBusy: (busy: boolean) => void;
  selected: RegionSelection | null;
  /** `editing` is true for an area the reader drew or is adjusting. */
  onSelect: (selection: RegionSelection | null, editing?: boolean) => void;
  editing: boolean;
  onEdit: () => void;
  /** The pictures on a page; asked only for pages the reader is looking at. */
  find: (page: number) => Promise<PageRegion[]>;
}

/** Text the user selected on one page, with its rectangles in PDF space. */
export interface PdfSelection {
  page: number;
  text: string;
  rects: number[][];
  /** Ctrl or Cmd was held when the selection was made: add it to the collection. */
  collect?: boolean;
  /** Bounding box of the selection in viewport (client) coordinates. */
  anchor: { left: number; top: number; right: number; bottom: number };
}

interface PdfViewProps {
  url: string;
  zoom: number;
  highlight?: Highlight | null;
  initialPage?: number;
  onLoaded?: (pageCount: number) => void;
  onPageChange?: (page: number) => void;
  onError?: (message: string) => void;
  label: string;
  marks?: Mark[];
  onMarkClick?: (id: string) => void;
  onSelection?: (selection: PdfSelection | null) => void;
  regions?: RegionControls;
  collected?: CollectedMark[];
  /** Places whose passing is reported through `onAnchor` (the outline). */
  anchors?: Anchor[];
  onAnchor?: (key: string | null) => void;
  /** "width" (the default) or the whole page at once. */
  fit?: "width" | "page";
}

/** Where a jump should leave the view; kept until the reader scrolls, through re-layout and zoom. */
interface Target extends Anchor {
  /** "top": a heading or page start near the top; "third": evidence with context above it. */
  align: "top" | "third";
}

type LoadState = { kind: "loading" } | { kind: "ready"; pdf: PDFDocumentProxy; base: { width: number; height: number } } | { kind: "error"; message: string };

const MAX_CANVAS_PIXELS = 12_000_000;

type Viewport = ReturnType<PDFPageProxy["getViewport"]>;

/** Map a PDF-space rectangle [x0, y0, x1, y1] to viewport CSS pixels (rotation-aware). */
export function toViewportRect(viewport: Viewport, rect: number[]): { left: number; top: number; width: number; height: number } {
  const [ax, ay] = viewport.convertToViewportPoint(rect[0] ?? 0, rect[1] ?? 0) as [number, number];
  const [bx, by] = viewport.convertToViewportPoint(rect[2] ?? 0, rect[3] ?? 0) as [number, number];
  return { left: Math.min(ax, bx), top: Math.min(ay, by), width: Math.abs(bx - ax), height: Math.abs(by - ay) };
}

/** Load a PDF with scripting, XFA and range streaming disabled. */
function usePdf(url: string): LoadState {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  useEffect(() => {
    let task: PDFDocumentLoadingTask | null = null;
    let cancelled = false;
    setState({ kind: "loading" });
    const controller = new AbortController();
    engineFetch(url, { signal: controller.signal, credentials: "same-origin" })
      .then(async (response) => {
        if (!response.ok) throw new Error(response.status === 410 ? "The PDF file is missing from the library folder." : "The PDF could not be loaded.");
        return new Uint8Array(await response.arrayBuffer());
      })
      .then(async (data) => {
        if (cancelled) return;
        task = getDocument({
          data,
          enableXfa: false,
          useWasm: false,
          useWorkerFetch: false,
          disableRange: true,
          disableStream: true,
          disableAutoFetch: true,
          isOffscreenCanvasSupported: false,
          maxImageSize: 25_000_000,
        } as Parameters<typeof getDocument>[0]);
        const pdf = await task.promise;
        const first = await pdf.getPage(1);
        const viewport = first.getViewport({ scale: 1 });
        if (!cancelled) setState({ kind: "ready", pdf, base: { width: viewport.width, height: viewport.height } });
      })
      .catch((error: unknown) => {
        if (cancelled || (error instanceof DOMException && error.name === "AbortError")) return;
        setState({ kind: "error", message: error instanceof Error && error.message.startsWith("The PDF") ? error.message : "This PDF could not be displayed." });
      });
    return () => {
      cancelled = true;
      controller.abort();
      void task?.destroy();
    };
  }, [url]);
  return state;
}

interface PageProps {
  density: number;
  pdf: PDFDocumentProxy;
  page: number;
  scale: number;
  base: { width: number; height: number };
  render: boolean;
  highlight: number[][] | null;
  phrase?: string | undefined;
  pageCount: number;
  marks: Mark[];
  onMarkClick: ((id: string) => void) | undefined;
  viewports: Map<number, Viewport>;
  highlightFigure: boolean;
  highlightSearched: boolean;
  highlightLens: boolean;
  highlightShape: number[][] | undefined;
  collected: CollectedMark[];
  regions: RegionControls | undefined;
  /** The page most in view: its pictures are looked up so they can be reached from the keyboard. */
  current: boolean;
}

/** A soft spotlight: everything but the evidence is dimmed a little. One element, so it costs nothing while scrolling. */
function PageLens({ boxes }: { boxes: Array<{ left: number; top: number; width: number; height: number }> }) {
  const left = Math.min(...boxes.map((box) => box.left));
  const top = Math.min(...boxes.map((box) => box.top));
  const right = Math.max(...boxes.map((box) => box.left + box.width));
  const bottom = Math.max(...boxes.map((box) => box.top + box.height));
  const pad = 10;
  return (
    <div className="pdf-page__lens" aria-hidden="true">
      <div className="pdf-page__lens-hole" style={{ left: left - pad, top: top - pad, width: right - left + pad * 2, height: bottom - top + pad * 2 }} />
    </div>
  );
}

// Only refine a unique text-layer quote inside the cited PDF coordinates.
function alignedQuote(layer: HTMLElement, phrase: string, bounds: Array<{left:number; top:number; width:number; height:number}>) {
  if (phrase.length < 16 || phrase.length > 1000) return null;
  const tokens = (s: string) => s.normalize("NFKC").replace(/\s+/gu, "");
  const target = tokens(phrase);
  const spans: Array<{node:Text; start:number; text:string}> = [];
  let joined = "";
  const walk = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    const text = tokens(node.nodeValue ?? "");
    if (text) spans.push({ node: node as Text, start: joined.length, text });
    joined += text;
  }
  const start = joined.indexOf(target);
  if (start < 0 || joined.lastIndexOf(target) !== start || target.length < 12) return null;
  const end = start + target.length;
  const origin = layer.getBoundingClientRect();
  const boxes = [];
  for (const span of spans) {
    if (span.start >= end || span.start + span.text.length <= start) continue;
    const raw = span.node.data;
    if (raw.normalize("NFKC") !== raw) return null;
    const offsets = Array.from(raw.matchAll(/\S/g), match => match.index!);
    const range = document.createRange();
    range.setStart(span.node, offsets[Math.max(0, start - span.start)]!);
    range.setEnd(span.node, offsets[Math.min(span.text.length, end - span.start) - 1]! + 1);
    for (const r of Array.from(range.getClientRects())) {
      const left = r.left - origin.left, top = r.top - origin.top;
      const x = left + r.width / 2, y = top + r.height / 2;
      if (!bounds.some(b => x >= b.left - 2 && x <= b.left+b.width+2 && y >= b.top-2 && y <= b.top+b.height+2)) return null;
      if (r.width && r.height) boxes.push({left,top,width:r.width,height:r.height});
    }
  }
  return boxes.length ? boxes : null;
}

function PdfPage({ phrase, density, pdf, page, scale, base, render, highlight, pageCount, marks, onMarkClick, viewports, highlightFigure, highlightSearched, highlightLens, highlightShape, collected, regions, current }: PageProps) {
  const sectionRef = useRef<HTMLElement>(null);
  const [layerRevision, redraw] = useState(0);
  const [found, setFound] = useState<PageRegion[]>([]);
  const [wanted, setWanted] = useState(false);
  const [hovered, setHovered] = useState(-1);
  const find = regions?.find;
  // Looked up when the pointer first reaches the page, or after the page has stayed in view for a moment.
  useEffect(() => {
    if (!find || !render || !current) return undefined;
    const timer = window.setTimeout(() => setWanted(true), 700);
    return () => window.clearTimeout(timer);
  }, [find, render, current]);
  useEffect(() => {
    if (!wanted || !find) return undefined;
    let active = true;
    find(page).then((value) => { if (active) setFound(value); }).catch(() => undefined);
    return () => { active = false; };
  }, [wanted, find, page]);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  const [boxes, setBoxes] = useState<Array<{ left: number; top: number; width: number; height: number }>>([]);
  const [failed, setFailed] = useState(false);
  const proxy = useRef<PDFPageProxy | null>(null);

  useEffect(() => {
    if (!render) return undefined;
    setFailed(false);
    let active = true;
    let task: RenderTask | null = null;
    let layer: TextLayer | null = null;
    let unbind: (() => void) | null = null;
    (async () => {
      try {
        const pdfPage = proxy.current ?? await pdf.getPage(page);
        proxy.current = pdfPage;
        if (!active) return;
        const viewport = pdfPage.getViewport({ scale });
        viewports.set(page, viewport);
        setSize({ width: viewport.width, height: viewport.height });
        const canvas = canvasRef.current;
        const text = textRef.current;
        if (!canvas || !text) return;
        const memory = (navigator as Navigator & { deviceMemory?: number }).deviceMemory;
        const budget = memory && memory <= 4 ? MAX_CANVAS_PIXELS / 2 : MAX_CANVAS_PIXELS;
        const ratio = Math.min(density, 8192 / Math.max(viewport.width, viewport.height),
          Math.sqrt(budget / Math.max(1, viewport.width * viewport.height)));
        canvas.width = Math.max(1, Math.round(viewport.width * ratio));
        canvas.height = Math.max(1, Math.round(viewport.height * ratio));
        // Keep CSS and evidence in viewport coordinates. Round only the backing store.
        canvas.style.width = `${viewport.width}px`;
        canvas.style.height = `${viewport.height}px`;
        const context = canvas.getContext("2d", { alpha: false });
        if (!context) throw new Error("canvas unavailable");
        task = pdfPage.render({
          canvas,
          canvasContext: context,
          viewport,
          annotationMode: AnnotationMode.DISABLE,
          transform: [canvas.width / viewport.width, 0, 0, canvas.height / viewport.height, 0, 0],
        });
        await task.promise;
        if (!active) return;
        text.replaceChildren();
        text.style.setProperty("--total-scale-factor", String(scale));
        text.style.setProperty("--scale-round-x", "1px");
        text.style.setProperty("--scale-round-y", "1px");
        const textContentSource = await pdfPage.getTextContent();
        if (!active) return;
        layer = new TextLayer({ textContentSource, container: text, viewport });
        await layer.render();
        if (!active) return;
        unbind = bindTextSelection(text);
        redraw(n => n + 1);
      } catch (error) {
        if (active && !(error instanceof Error && error.name === "RenderingCancelledException")) setFailed(true);
      }
    })();
    return () => {
      active = false;
      task?.cancel();
      layer?.cancel();
      unbind?.();
      // Release the bitmap of pages that scrolled far away.
      const canvas = canvasRef.current;
      if (canvas) { canvas.width = 0; canvas.height = 0; }
      textRef.current?.replaceChildren();
    };
  }, [pdf, page, scale, render, viewports, density]);

  useEffect(() => {
    if (!highlight || !highlight.length) { setBoxes([]); return; }
    let active = true;
    void (proxy.current ? Promise.resolve(proxy.current) : pdf.getPage(page)).then((pdfPage) => {
      proxy.current = pdfPage;
      if (!active) return;
      const viewport = pdfPage.getViewport({ scale });
      const broad = highlight.filter((rect) => rect.length >= 4).map((rect) => {
        const box = toViewportRect(viewport, rect);
        const left = Math.max(0, box.left);
        const top = Math.max(0, box.top);
        return { left, top, width: Math.max(0, Math.min(viewport.width, box.left + box.width) - left),
          height: Math.max(0, Math.min(viewport.height, box.top + box.height) - top) };
      });
      const precise = phrase && textRef.current ? alignedQuote(textRef.current, phrase, broad) : null;
      setBoxes(precise ?? broad);
    });
    return () => { active = false; };
  }, [highlight, pdf, page, scale, phrase, layerRevision]);

  const [markBoxes, setMarkBoxes] = useState<Array<{ id: string; color: string; active: boolean; figure: boolean; boxes: Array<{ left: number; top: number; width: number; height: number }> }>>([]);
  useEffect(() => {
    if (!marks.length) { setMarkBoxes([]); return undefined; }
    let active = true;
    void (proxy.current ? Promise.resolve(proxy.current) : pdf.getPage(page)).then((pdfPage) => {
      proxy.current = pdfPage;
      if (!active) return;
      const viewport = pdfPage.getViewport({ scale });
      setMarkBoxes(marks.map((mark) => ({ id: mark.id, color: mark.color, active: Boolean(mark.active), figure: Boolean(mark.figure),
        boxes: mark.rects.filter((rect) => rect.length >= 4).map((rect) => toViewportRect(viewport, rect)) })));
    });
    return () => { active = false; };
  }, [marks, pdf, page, scale]);

  const [drawn, setDrawn] = useState<{ highlight: string; marks: Record<string, string>; collected: Array<{ key: string; n: number; figure: boolean; boxes: ReturnType<typeof toViewportRect>[]; outline: string }> }>(
    { highlight: "", marks: {}, collected: [] });
  useEffect(() => {
    if (!highlightShape && !collected.length && !marks.some((mark) => mark.shape)) { setDrawn({ highlight: "", marks: {}, collected: [] }); return undefined; }
    let active = true;
    void (proxy.current ? Promise.resolve(proxy.current) : pdf.getPage(page)).then((pdfPage) => {
      proxy.current = pdfPage;
      if (!active) return;
      const view = pdfPage.getViewport({ scale });
      const outline = (shape: number[][] | undefined) => (shape ?? []).map((point) =>
        view.convertToViewportPoint(point[0] ?? 0, point[1] ?? 0).join(",")).join(" ");
      setDrawn({
        highlight: outline(highlightShape),
        marks: Object.fromEntries(marks.filter((mark) => mark.shape).map((mark) => [mark.id, outline(mark.shape)])),
        collected: collected.map((item) => ({ key: item.key, n: item.n, figure: item.figure, outline: outline(item.shape),
          boxes: item.rects.filter((rect) => rect.length >= 4).map((rect) => toViewportRect(view, rect)) })),
      });
    });
    return () => { active = false; };
  }, [highlightShape, collected, marks, pdf, page, scale]);

  const width = size?.width ?? base.width * scale;
  const height = size?.height ?? base.height * scale;
  const viewport = viewports.get(page);
  const toPoints = (shape: number[][]) => shape.map((point) => {
    const [x = 0, y = 0] = viewport?.convertToViewportPoint(point[0] ?? 0, point[1] ?? 0) as number[] ?? [];
    return { x, y };
  });
  const onPage = (rect: number[], shape?: number[][]): Selected => {
    if (shape?.length && viewport) { const points = toPoints(shape); return { ...boundsOf(points), points }; }
    return toViewportRect(viewport as Viewport, rect);
  };
  const ready = Boolean(viewport && size);
  const foundBoxes = regions && ready ? found.map((region) => ({ ...onPage(region.rect, region.shape), caption: region.caption })) : [];
  const selectedArea: Selected | null = regions?.selected?.page === page && ready ? onPage(regions.selected.rect, regions.selected.shape) : null;
  const describe = (area: Selected): RegionSelection | null => {
    if (!viewport) return null;
    if (!area.points) return { page, rect: pdfRectFromBox(viewport, area) };
    const shape = pdfShapeFromPoints(viewport, area.points);
    return { page, rect: boundsOfPdf(shape), shape };
  };
  const select = (area: Selected) => {
    const value = describe(area);
    if (!value) return;
    window.getSelection()?.removeAllRanges();
    regions?.onSelect(value, true);
  };
  // A detected picture keeps the file's own outline exactly, not one rebuilt from screen pixels.
  const detected = (index: number): RegionSelection | null => {
    const region = found[index];
    return region ? { page, rect: region.rect, ...(region.shape ? { shape: region.shape } : {}) } : null;
  };
  const pick = (index: number) => {
    const value = detected(index);
    if (value) { window.getSelection()?.removeAllRanges(); regions?.onSelect(value, false); }
  };
  const point = (event: { clientX: number; clientY: number }) => {
    const bounds = sectionRef.current?.getBoundingClientRect();
    return { x: event.clientX - (bounds?.left ?? 0), y: event.clientY - (bounds?.top ?? 0) };
  };
  /** A press on the page itself: Alt+drag selects an area; a click (no drag) on a picture selects it.
   *  Anything else is left to text selection. */
  const onPagePress = (event: ReactPointerEvent<HTMLElement>) => {
    if (!regions || event.button !== 0) return;
    const target = event.target as HTMLElement;
    if (target.closest(".region-layer")) return;
    const from = point(event);
    if (event.altKey) {
      event.preventDefault();
      let box = boxBetween(from, from, { width, height });
      track((next) => { box = boxBetween(from, point(next), { width, height }); }, (released) => {
        if (released && box.width >= MIN_REGION_PX && box.height >= MIN_REGION_PX) select(box);
      });
      return;
    }
    const start = { x: event.clientX, y: event.clientY };
    const collecting = event.ctrlKey || event.metaKey;
    // Text is under the pointer: the press belongs to text selection.
    const onText = target.tagName === "SPAN";
    // A press on a picture (away from any text) is about the picture. Without this, a hand that slips
    // a few pixels starts selecting the paragraphs around it, which also drops the picture.
    if (!onText && (smallestAt(foundBoxes, from.x, from.y) >= 0 || (selectedArea !== null && within(selectedArea, from.x, from.y)))) {
      event.preventDefault();
      window.getSelection()?.removeAllRanges();
    }
    track(() => undefined, (released) => {
      if (!released || Math.hypot(released.clientX - start.x, released.clientY - start.y) > 4) return;
      if (window.getSelection()?.toString()) return;
      const index = onText ? -1 : smallestAt(foundBoxes, from.x, from.y);
      // The current selection counts as one thing under the pointer: clicking it again changes nothing,
      // and Ctrl + click collects exactly it, even where it was drawn by hand.
      const onSelected = !onText && selectedArea !== null && within(selectedArea, from.x, from.y);
      const value = index >= 0 ? detected(index) : null;
      if (collecting) {
        const target = onSelected ? regions.selected : value;
        if (target) regions.onCollect(target);
      } else if (onSelected) return;
      else if (value) pick(index);
      else if (regions.selected) regions.onSelect(null);
    });
  };
  const selectDefault = useRef<() => void>(() => undefined);
  selectDefault.current = () => select({ left: width * 0.2, top: height * 0.2, width: width * 0.6, height: height * 0.3 });
  useEffect(() => {
    const element = sectionRef.current;
    const handle = () => selectDefault.current();
    element?.addEventListener("region-default", handle);
    return () => element?.removeEventListener("region-default", handle);
  }, []);
  const onPageMove = (event: ReactPointerEvent) => {
    if (!regions || event.buttons) return;
    const at = point(event);
    const index = smallestAt(foundBoxes, at.x, at.y);
    if (index !== hovered) setHovered(index);
  };
  return (
    <section ref={sectionRef} className="pdf-page" data-page={page} aria-label={`Page ${page} of ${pageCount}`} style={{ width, height }}
      onPointerDown={onPagePress} onPointerEnter={regions ? () => setWanted(true) : undefined} onPointerMove={onPageMove}
      onPointerLeave={() => setHovered(-1)}>
      <canvas ref={canvasRef} className="pdf-page__canvas" aria-hidden="true" />
      {markBoxes.map((mark) => mark.boxes.map((box, index) => (drawn.marks[mark.id] ? (
        <svg key={`${mark.id}-${index}`} className={`pdf-outline pdf-outline--mark pdf-mark--${mark.color}`} width={width} height={height}
          data-mark={mark.id} aria-hidden="true"><polygon points={drawn.marks[mark.id]} /></svg>
      ) : (
        <div key={`${mark.id}-${index}`} className={`pdf-mark pdf-mark--${mark.color}${mark.active ? " pdf-mark--active" : ""}${mark.figure ? " pdf-mark--figure" : ""}`} style={box}
          data-mark={mark.id} aria-hidden="true" />
      ))))}
      <div ref={textRef} className="textLayer" onClick={(event) => {
        // A click (not a drag) on a highlight opens its note.
        if (!onMarkClick || !markBoxes.length || window.getSelection()?.toString()) return;
        const bounds = event.currentTarget.getBoundingClientRect();
        const x = event.clientX - bounds.left;
        const y = event.clientY - bounds.top;
        const hit = markBoxes.find((mark) => mark.boxes.some((box) => x >= box.left && x <= box.left + box.width && y >= box.top && y <= box.top + box.height));
        if (hit) onMarkClick(hit.id);
      }} />
      {drawn.collected.map((item) => (
        <div key={item.key} aria-hidden="true">
          {item.outline ? <svg className="pdf-outline pdf-outline--collected" width={width} height={height}><polygon points={item.outline} /></svg>
            : item.boxes.map((box, index) => (
              <div key={index} className={item.figure ? "pdf-collected pdf-collected--figure" : "pdf-collected"} style={box} />
            ))}
          {item.boxes[0] ? <span className="pdf-collected__n" style={{ left: item.boxes[0].left, top: item.boxes[0].top }}>{item.n}</span> : null}
        </div>
      ))}
      {drawn.highlight ? (
        <svg className="pdf-outline pdf-outline--evidence" width={width} height={height} data-evidence="first" aria-hidden="true"><polygon points={drawn.highlight} /></svg>
      ) : null}
      {highlightLens && !drawn.highlight && boxes.length ? <PageLens boxes={boxes} /> : null}
      {!drawn.highlight && boxes.map((box, index) => (
        <div key={index} className={`pdf-page__highlight${highlightFigure ? " pdf-page__highlight--figure" : ""}${highlightSearched ? " pdf-page__highlight--searched" : ""}`} style={box}
          data-evidence={index === 0 ? "first" : undefined} aria-hidden="true" />
      ))}
      {failed ? <p className="pdf-page__error">This page could not be displayed.</p> : null}
      {!render ? <span className="pdf-page__placeholder" aria-hidden="true">{page}</span> : null}
      {regions && render && size ? (
        <RegionLayer page={page} host={sectionRef} size={{ width, height }} drawing={regions.drawing} found={foundBoxes} hovered={hovered}
          selected={selectedArea} editing={regions.editing} onEdit={regions.onEdit}
          onCollect={() => { if (regions.selected) regions.onCollect(regions.selected); }}
          onDraw={select} onPick={pick} onAdjust={select} onDismiss={() => regions.onSelect(null)}
          onBusy={regions.onBusy} />
      ) : null}
    </section>
  );
}

const NO_MARKS: Mark[] = [];
const NO_COLLECTED: CollectedMark[] = [];
const NO_ANCHORS: Anchor[] = [];

/** Merge per-span rectangles into one rectangle per line. */
function mergeLines(rects: Array<{ left: number; top: number; right: number; bottom: number }>) {
  const lines: Array<{ left: number; top: number; right: number; bottom: number }> = [];
  for (const rect of [...rects].sort((a, b) => a.top - b.top || a.left - b.left)) {
    const line = lines.find((item) => Math.abs(item.top - rect.top) < (rect.bottom - rect.top) * 0.6 && rect.left - item.right < 40);
    if (line) {
      line.left = Math.min(line.left, rect.left);
      line.right = Math.max(line.right, rect.right);
      line.top = Math.min(line.top, rect.top);
      line.bottom = Math.max(line.bottom, rect.bottom);
    } else lines.push({ ...rect });
  }
  return lines;
}

export const PdfView = forwardRef<PdfViewHandle, PdfViewProps>(function PdfView(
  { url, zoom, highlight = null, initialPage = 1, onLoaded, onPageChange, onError, label, marks = NO_MARKS, onMarkClick, onSelection, regions, collected = NO_COLLECTED,
    anchors = NO_ANCHORS, onAnchor, fit: fitMode = "width" }, ref,
) {
  const [inView, setInView] = useState(initialPage);
  const state = usePdf(url);
  const [density, setDensity] = useState(() => window.devicePixelRatio || 1);
  useEffect(() => {
    // A monitor move can change the raster scale without changing the layout.
    const query = window.matchMedia?.(`(resolution: ${density}dppx)`);
    const sync = () => setDensity(window.devicePixelRatio || 1);
    query?.addEventListener?.("change", sync);
    return () => query?.removeEventListener?.("change", sync);
  }, [density]);
  const viewports = useRef(new Map<number, Viewport>()).current;
  const scroller = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [viewHeight, setViewHeight] = useState(0);
  const pinned = useRef<Target | null>(null);
  /** The reading line's place, as a page and how far down it, restored after a change of scale. */
  const place = useRef<{ page: number; fraction: number } | null>(null);
  const settling = useRef(0);
  const [visible, setVisible] = useState<Set<number>>(() => new Set([initialPage]));
  const currentPage = useRef(initialPage);
  const positioned = useRef(false);

  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element) return undefined;
    const observer = new ResizeObserver(([entry]) => { setWidth(entry?.contentRect.width ?? 0); setViewHeight(element.clientHeight); });
    observer.observe(element);
    setWidth(element.clientWidth);
    setViewHeight(element.clientHeight);
    return () => observer.disconnect();
  }, []);

  const pageCount = state.kind === "ready" ? state.pdf.numPages : 0;
  useEffect(() => { if (state.kind === "ready") onLoaded?.(state.pdf.numPages); }, [state, onLoaded]);
  useEffect(() => { if (state.kind === "error") onError?.(state.message); }, [state, onError]);

  const base = state.kind === "ready" ? state.base : { width: 612, height: 792 };
  const across = width > 0 ? (width - 32) / base.width : 1;
  const fit = Math.max(0.2, fitMode === "page" && viewHeight > 0 ? Math.min(across, (viewHeight - 24) / base.height) : Math.max(0.3, across));
  const scale = Math.round(fit * zoom * 1000) / 1000;

  const pageElement = (page: number) => scroller.current?.querySelector<HTMLElement>(`[data-page="${page}"]`) ?? null;

  /** Scroll a target into place at the current scale. */
  const scrollRequest = useRef(0);
  const apply = useCallback(async (target: Target, behavior: ScrollBehavior) => {
    const root = scroller.current;
    const request = ++scrollRequest.current;
    const element = pageElement(target.page);
    if (!root || !element || state.kind !== "ready") return;
    let top = element.offsetTop - 12;
    // With the whole page in view, a citation is shown as the page itself, nothing cut off.
    if (target.rect && target.rect.length >= 4 && !(fitMode === "page" && target.align === "third" && element.offsetHeight <= root.clientHeight)) {
      const pdfPage = await state.pdf.getPage(target.page);
      if (request !== scrollRequest.current || pinned.current !== target || scroller.current !== root) return;
      const box = toViewportRect(pdfPage.getViewport({ scale }), target.rect);
      top = element.offsetTop + box.top - (target.align === "third" ? root.clientHeight / 3 : Math.min(20, readingLine(root.clientHeight) / 2));
    }
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    root.scrollTo({ top: Math.max(0, top), behavior: reduce ? "instant" : behavior });
  }, [state, scale, fitMode]); // eslint-disable-line react-hooks/exhaustive-deps

  // Reported through a ref, so scrolling never re-binds listeners.
  const reports = useRef({ onPageChange, onAnchor, anchors, scale });
  reports.current = { onPageChange, onAnchor, anchors, scale };
  const anchorKey = useRef<string | null>(null);
  const announce = (page: number, key: string | null) => {
    if (page !== currentPage.current) { currentPage.current = page; setInView(page); reports.current.onPageChange?.(page); }
    if (key !== anchorKey.current) { anchorKey.current = key; reports.current.onAnchor?.(key); }
  };

  /** Work out the page and outline entry at the reading line (or keep those of a pinned jump). */
  const update = useCallback(() => {
    const root = scroller.current;
    if (!root) return;
    const boxes = Array.from(root.querySelectorAll<HTMLElement>(".pdf-page"), (element) =>
      ({ page: Number(element.dataset.page), top: element.offsetTop, height: element.offsetHeight }));
    if (!boxes.length) return;
    const line = root.scrollTop + readingLine(root.clientHeight);
    // At the very end the last pages can never reach the line: the last one in view is being read.
    const ended = root.scrollTop > 0 && root.scrollTop + root.clientHeight >= root.scrollHeight - 2;
    const page = ended ? pageAt(boxes, root.scrollTop + root.clientHeight - 40) : pageAt(boxes, line);
    const box = boxes.find((item) => item.page === page);
    if (box?.height) place.current = { page, fraction: (line - box.top) / box.height };
    const jump = pinned.current;
    if (jump) { announce(jump.page, jump.key || null); return; }
    const offsetOf = (anchor: Anchor) => {
      const sheet = boxes.find((item) => item.page === anchor.page);
      if (!sheet) return null;
      if (!anchor.rect) return sheet.top;
      const viewport = viewports.get(anchor.page);
      if (!viewport || Math.abs(viewport.scale - reports.current.scale) > 0.001) return null;
      return sheet.top + toViewportRect(viewport, anchor.rect).top;
    };
    announce(page, anchorAt(reports.current.anchors, ended ? root.scrollTop + root.clientHeight : line, page, offsetOf));
  }, [viewports]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = useCallback((target: Target, behavior: ScrollBehavior) => {
    pinned.current = target;
    announce(target.page, target.key || null);
    // Gliding across many pages would draw every one of them on the way.
    // Outline navigation updates the page field immediately. Bring the sheet into
    // view synchronously even when its precise PDF coordinates are still loading.
    const distance = Math.abs(target.page - (place.current?.page ?? initialPage));
    const far = distance > 2 || (target.align === "top" && distance > 0);
    if (far && target.rect) {
      const element = pageElement(target.page);
      if (element) scroller.current?.scrollTo({ top: Math.max(0, element.offsetTop - 12), behavior: "instant" });
    }
    void apply(target, far ? "auto" : behavior);
  }, [apply, initialPage]); // eslint-disable-line react-hooks/exhaustive-deps

  useImperativeHandle(ref, () => ({
    scrollToPage: (page: number, behavior: ScrollBehavior = "auto") => go({ key: "", page, align: "top" }, behavior),
    scrollToRect: (page: number, rect: number[] | undefined, behavior: ScrollBehavior = "smooth") => go({ key: "", page, rect, align: "third" }, behavior),
    spot: () => place.current,
    restore: (spot: ReadingSpot) => {
      const root = scroller.current;
      const sheet = pageElement(spot.page);
      if (!root || !sheet) return;
      ++scrollRequest.current;
      pinned.current = null;
      settling.current = 0;
      const near = Math.abs(spot.page - currentPage.current) <= 2;
      const motion = !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      root.scrollTo({ top: sheet.offsetTop + spot.fraction * sheet.offsetHeight - readingLine(root.clientHeight),
        behavior: motion && near ? "smooth" : "instant" });
      root.focus({ preventScroll: true });
    },
    jumpTo: (anchor: Anchor) => go({ ...anchor, align: "top" }, "smooth"),
    pageWidth: () => (state.kind === "ready" ? state.base.width : 0),
  }), [go, state]);

  useEffect(() => {
    const root = scroller.current;
    if (!root) return undefined;
    let frame = 0;
    const onScroll = () => { window.cancelAnimationFrame(frame); frame = window.requestAnimationFrame(update); };
    // Only the reader's own input releases a jump; scrolling that a jump or re-layout causes does not.
    const release = () => { pinned.current = null; settling.current = 0; };
    const onKey = (event: KeyboardEvent) => { if (/^(Arrow|Page|Home|End| )/.test(event.key)) release(); };
    root.addEventListener("scroll", onScroll, { passive: true });
    root.addEventListener("wheel", release, { passive: true });
    root.addEventListener("touchstart", release, { passive: true });
    root.addEventListener("pointerdown", release);
    root.addEventListener("keydown", onKey);
    return () => {
      window.cancelAnimationFrame(frame);
      root.removeEventListener("scroll", onScroll);
      root.removeEventListener("wheel", release);
      root.removeEventListener("touchstart", release);
      root.removeEventListener("pointerdown", release);
      root.removeEventListener("keydown", onKey);
    };
  }, [update]);

  // Pages change size as they are drawn, and all of them when the scale changes: keep the place.
  const scaled = useRef(scale);
  useLayoutEffect(() => {
    if (scaled.current !== scale) { scaled.current = scale; settling.current = Date.now() + 1500; }
  }, [scale]);
  useEffect(() => {
    const pages = scroller.current?.querySelector(".pdf-view__pages");
    if (!pages || typeof ResizeObserver !== "function") return undefined;
    const observer = new ResizeObserver(() => {
      const root = scroller.current;
      if (!root || !positioned.current) return;
      if (pinned.current) { void apply(pinned.current, "auto"); return; }
      const kept = place.current;
      const element = kept ? pageElement(kept.page) : null;
      if (kept && element && Date.now() < settling.current) {
        root.scrollTop = element.offsetTop + kept.fraction * element.offsetHeight - readingLine(root.clientHeight);
      } else update();
    });
    observer.observe(pages);
    return () => observer.disconnect();
  }, [apply, update, state.kind]); // eslint-disable-line react-hooks/exhaustive-deps

  // Where to start; afterwards the view moves only when asked, or when a new citation arrives.
  const shownHighlight = useRef<Highlight | null>(null);
  useEffect(() => {
    if (state.kind !== "ready" || width === 0) return undefined;
    const fresh = highlight !== null && highlight !== shownHighlight.current;
    if (positioned.current && !fresh) return undefined;
    const frame = window.requestAnimationFrame(() => {
      const first = !positioned.current;
      positioned.current = true;
      shownHighlight.current = highlight;
      go(highlight && highlight.rects.length ? { key: "", page: highlight.page, rect: highlight.rects[0], align: "third" }
        : { key: "", page: highlight?.page ?? initialPage, align: "top" }, first ? "auto" : "smooth");
    });
    return () => window.cancelAnimationFrame(frame);
  }, [state, highlight, width, go]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (positioned.current) update(); }, [anchors, update]);

  // Report a selection inside one page's text, with its rectangles in PDF space.
  useEffect(() => {
    const root = scroller.current;
    if (!root || !onSelection) return undefined;
    const report = (collect = false) => {
      const selection = window.getSelection();
      if (!selection || selection.isCollapsed || !selection.rangeCount) { onSelection(null); return; }
      const range = selection.getRangeAt(0);
      const start = (range.startContainer instanceof Element ? range.startContainer : range.startContainer.parentElement)?.closest<HTMLElement>(".pdf-page");
      const end = (range.endContainer instanceof Element ? range.endContainer : range.endContainer.parentElement)?.closest<HTMLElement>(".pdf-page");
      if (!start || start !== end || !root.contains(start)) { onSelection(null); return; }
      const page = Number(start.dataset.page);
      const viewport = viewports.get(page);
      const text = selection.toString().replace(/\s+/g, " ").trim();
      if (!viewport || text.length < 2) { onSelection(null); return; }
      const bounds = start.getBoundingClientRect();
      const client = Array.from(range.getClientRects()).filter((rect) => rect.width > 1 && rect.height > 1);
      const lines = mergeLines(client.map((rect) => ({ left: rect.left - bounds.left, top: rect.top - bounds.top, right: rect.right - bounds.left, bottom: rect.bottom - bounds.top })));
      const rects = lines.slice(0, 64).map((line) => {
        const [ax, ay] = viewport.convertToPdfPoint(line.left, line.top) as [number, number];
        const [bx, by] = viewport.convertToPdfPoint(line.right, line.bottom) as [number, number];
        return [Math.min(ax, bx), Math.min(ay, by), Math.max(ax, bx), Math.max(ay, by)].map((value) => Math.round(value * 100) / 100);
      });
      const outer = range.getBoundingClientRect();
      onSelection({ page, text: text.slice(0, 4000), rects, ...(collect ? { collect } : {}), anchor: { left: outer.left, top: outer.top, right: outer.right, bottom: outer.bottom } });
    };
    const onUp = (event: MouseEvent) => { const collect = event.ctrlKey || event.metaKey; window.setTimeout(() => report(collect), 0); };
    const onKey = (event: KeyboardEvent) => { if (event.shiftKey || event.key === "Escape") window.setTimeout(() => report(), 0); };
    root.addEventListener("mouseup", onUp);
    root.addEventListener("keyup", onKey);
    // Keep the toolbar beside the selection while the page scrolls.
    let frame = 0;
    const onScroll = () => { window.cancelAnimationFrame(frame); frame = window.requestAnimationFrame(() => report()); };
    root.addEventListener("scroll", onScroll, { passive: true });
    return () => { root.removeEventListener("mouseup", onUp); root.removeEventListener("keyup", onKey); root.removeEventListener("scroll", onScroll); };
  }, [onSelection, viewports]);

  const marksByPage = useMemo(() => {
    const map = new Map<number, Mark[]>();
    for (const mark of marks) map.set(mark.page, [...(map.get(mark.page) ?? []), mark]);
    return map;
  }, [marks]);

  const collectedByPage = useMemo(() => {
    const map = new Map<number, CollectedMark[]>();
    for (const item of collected) map.set(item.page, [...(map.get(item.page) ?? []), item]);
    return map;
  }, [collected]);

  // Pages near the view are drawn; the rest are placeholders of the same size.
  useEffect(() => {
    const root = scroller.current;
    if (state.kind !== "ready" || !root) return undefined;
    const renderer = new IntersectionObserver((entries) => {
      setVisible((current) => {
        const next = new Set(current);
        for (const entry of entries) {
          const page = Number((entry.target as HTMLElement).dataset.page);
          if (entry.isIntersecting) next.add(page);
          else next.delete(page);
        }
        return next;
      });
    }, { root, rootMargin: "120% 0px" });
    root.querySelectorAll("[data-page]").forEach((element) => renderer.observe(element));
    return () => renderer.disconnect();
  }, [state, pageCount]);

  return (
    <div className="pdf-view" ref={scroller} role="document" aria-label={label} tabIndex={0}>
      {state.kind === "loading" ? <div className="pdf-view__state" role="status"><span className="spinner" aria-hidden="true" /> Opening PDF…</div> : null}
      {state.kind === "error" ? <div className="pdf-view__state pdf-view__state--error" role="alert">{state.message}</div> : null}
      {state.kind === "ready" ? (
        <div className="pdf-view__pages">
          {Array.from({ length: pageCount }, (_, index) => index + 1).map((page) => (
            <PdfPage
              density={density}
              key={page}
              pdf={state.pdf}
              page={page}
              scale={scale}
              base={base}
              pageCount={pageCount}
              render={visible.has(page)}
              phrase={highlight?.page === page && !highlight.figure ? highlight.quote : undefined}
              highlight={highlight && highlight.page === page ? highlight.rects : null}
              marks={marksByPage.get(page) ?? NO_MARKS}
              onMarkClick={onMarkClick}
              viewports={viewports}
              highlightFigure={Boolean(highlight?.figure)}
              highlightSearched={Boolean(highlight?.searched)}
              highlightLens={Boolean(highlight?.lens)}
              highlightShape={highlight?.page === page ? highlight.shape : undefined}
              collected={collectedByPage.get(page) ?? NO_COLLECTED}
              regions={regions}
              current={inView === page}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
});
