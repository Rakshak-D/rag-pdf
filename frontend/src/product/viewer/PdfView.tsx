import { forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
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
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

GlobalWorkerOptions.workerSrc = workerUrl;

export interface Highlight {
  page: number;
  rects: number[][];
}

export interface PdfViewHandle {
  scrollToPage: (page: number, behavior?: ScrollBehavior) => void;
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
    fetch(url, { signal: controller.signal, credentials: "same-origin" })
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
  pdf: PDFDocumentProxy;
  page: number;
  scale: number;
  base: { width: number; height: number };
  render: boolean;
  highlight: number[][] | null;
  pageCount: number;
}

function PdfPage({ pdf, page, scale, base, render, highlight, pageCount }: PageProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  const [boxes, setBoxes] = useState<Array<{ left: number; top: number; width: number; height: number }>>([]);
  const [failed, setFailed] = useState(false);
  const proxy = useRef<PDFPageProxy | null>(null);

  useEffect(() => {
    if (!render) return undefined;
    let active = true;
    let task: RenderTask | null = null;
    let layer: TextLayer | null = null;
    (async () => {
      try {
        const pdfPage = proxy.current ?? await pdf.getPage(page);
        proxy.current = pdfPage;
        if (!active) return;
        const viewport = pdfPage.getViewport({ scale });
        setSize({ width: viewport.width, height: viewport.height });
        const canvas = canvasRef.current;
        const text = textRef.current;
        if (!canvas || !text) return;
        const ratio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(MAX_CANVAS_PIXELS / Math.max(1, viewport.width * viewport.height)));
        canvas.width = Math.floor(viewport.width * ratio);
        canvas.height = Math.floor(viewport.height * ratio);
        canvas.style.width = `${Math.floor(viewport.width)}px`;
        canvas.style.height = `${Math.floor(viewport.height)}px`;
        const context = canvas.getContext("2d", { alpha: false });
        if (!context) throw new Error("canvas unavailable");
        task = pdfPage.render({
          canvas,
          canvasContext: context,
          viewport,
          annotationMode: AnnotationMode.DISABLE,
          ...(ratio === 1 ? {} : { transform: [ratio, 0, 0, ratio, 0, 0] }),
        });
        await task.promise;
        if (!active) return;
        text.replaceChildren();
        text.style.setProperty("--total-scale-factor", String(scale));
        text.style.setProperty("--scale-round-x", "1px");
        text.style.setProperty("--scale-round-y", "1px");
        layer = new TextLayer({ textContentSource: await pdfPage.getTextContent(), container: text, viewport });
        await layer.render();
      } catch (error) {
        if (active && !(error instanceof Error && error.name === "RenderingCancelledException")) setFailed(true);
      }
    })();
    return () => {
      active = false;
      task?.cancel();
      layer?.cancel();
      // Release the bitmap of pages that scrolled far away.
      const canvas = canvasRef.current;
      if (canvas) { canvas.width = 0; canvas.height = 0; }
      textRef.current?.replaceChildren();
    };
  }, [pdf, page, scale, render]);

  useEffect(() => {
    if (!highlight || !highlight.length) { setBoxes([]); return; }
    let active = true;
    void (proxy.current ? Promise.resolve(proxy.current) : pdf.getPage(page)).then((pdfPage) => {
      proxy.current = pdfPage;
      if (!active) return;
      const viewport = pdfPage.getViewport({ scale });
      setBoxes(highlight.filter((rect) => rect.length >= 4).map((rect) => {
        const box = toViewportRect(viewport, rect);
        return { left: box.left - 2, top: box.top - 2, width: box.width + 4, height: box.height + 4 };
      }));
    });
    return () => { active = false; };
  }, [highlight, pdf, page, scale]);

  const width = size?.width ?? base.width * scale;
  const height = size?.height ?? base.height * scale;
  return (
    <section className="pdf-page" data-page={page} aria-label={`Page ${page} of ${pageCount}`} style={{ width, height }}>
      <canvas ref={canvasRef} className="pdf-page__canvas" aria-hidden="true" />
      <div ref={textRef} className="textLayer" />
      {boxes.map((box, index) => (
        <div key={index} className="pdf-page__highlight" style={box} data-evidence={index === 0 ? "first" : undefined} aria-hidden="true" />
      ))}
      {failed ? <p className="pdf-page__error">This page could not be displayed.</p> : null}
      {!render ? <span className="pdf-page__placeholder" aria-hidden="true">{page}</span> : null}
    </section>
  );
}

export const PdfView = forwardRef<PdfViewHandle, PdfViewProps>(function PdfView(
  { url, zoom, highlight = null, initialPage = 1, onLoaded, onPageChange, onError, label }, ref,
) {
  const state = usePdf(url);
  const scroller = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [visible, setVisible] = useState<Set<number>>(() => new Set([initialPage]));
  const currentPage = useRef(initialPage);
  const positioned = useRef(false);

  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element) return undefined;
    const observer = new ResizeObserver(([entry]) => setWidth(entry?.contentRect.width ?? 0));
    observer.observe(element);
    setWidth(element.clientWidth);
    return () => observer.disconnect();
  }, []);

  const pageCount = state.kind === "ready" ? state.pdf.numPages : 0;
  useEffect(() => { if (state.kind === "ready") onLoaded?.(state.pdf.numPages); }, [state, onLoaded]);
  useEffect(() => { if (state.kind === "error") onError?.(state.message); }, [state, onError]);

  const base = state.kind === "ready" ? state.base : { width: 612, height: 792 };
  const fit = width > 0 ? Math.max(0.3, (width - 32) / base.width) : 1;
  const scale = Math.round(fit * zoom * 1000) / 1000;

  const scrollToPage = useCallback((page: number, behavior: ScrollBehavior = "auto") => {
    const element = scroller.current?.querySelector<HTMLElement>(`[data-page="${page}"]`);
    if (!element || !scroller.current) return;
    scroller.current.scrollTo({ top: element.offsetTop - 12, behavior });
  }, []);
  useImperativeHandle(ref, () => ({ scrollToPage }), [scrollToPage]);

  // Two observers: one renders pages near the viewport (with a margin), the other
  // reports the page occupying most of the visible area (no margin).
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
    const shown = new Map<number, number>();
    const tracker = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        shown.set(Number((entry.target as HTMLElement).dataset.page), entry.isIntersecting ? entry.intersectionRect.height : 0);
      }
      let best = currentPage.current;
      let bestHeight = 0;
      for (const [page, height] of shown) if (height > bestHeight) { best = page; bestHeight = height; }
      if (bestHeight > 0 && best !== currentPage.current) {
        currentPage.current = best;
        onPageChange?.(best);
      }
    }, { root, threshold: Array.from({ length: 21 }, (_, index) => index / 20) });
    root.querySelectorAll("[data-page]").forEach((element) => { renderer.observe(element); tracker.observe(element); });
    return () => { renderer.disconnect(); tracker.disconnect(); };
  }, [state, pageCount, onPageChange]);

  // Bring the cited passage into view once its page has been laid out.
  useEffect(() => {
    if (state.kind !== "ready" || width === 0) return;
    const target = highlight?.page ?? initialPage;
    const frame = window.requestAnimationFrame(() => {
      const root = scroller.current;
      const page = root?.querySelector<HTMLElement>(`[data-page="${target}"]`);
      if (!root || !page) return;
      if (highlight && highlight.rects.length) {
        const first = highlight.rects[0] ?? [];
        void state.pdf.getPage(target).then((pdfPage) => {
          const viewport = pdfPage.getViewport({ scale });
          const top = page.offsetTop + toViewportRect(viewport, first).top;
          root.scrollTo({ top: Math.max(0, top - root.clientHeight / 3), behavior: positioned.current ? "smooth" : "auto" });
          positioned.current = true;
        });
      } else if (!positioned.current) {
        root.scrollTo({ top: page.offsetTop - 12 });
        positioned.current = true;
      }
    });
    return () => window.cancelAnimationFrame(frame);
    // Scale changes re-run this so the evidence stays in view after zooming.
  }, [state, highlight, initialPage, width, scale]);

  return (
    <div className="pdf-view" ref={scroller} role="document" aria-label={label} tabIndex={0}>
      {state.kind === "loading" ? <div className="pdf-view__state" role="status"><span className="spinner" aria-hidden="true" /> Opening PDF…</div> : null}
      {state.kind === "error" ? <div className="pdf-view__state pdf-view__state--error" role="alert">{state.message}</div> : null}
      {state.kind === "ready" ? (
        <div className="pdf-view__pages">
          {Array.from({ length: pageCount }, (_, index) => index + 1).map((page) => (
            <PdfPage
              key={page}
              pdf={state.pdf}
              page={page}
              scale={scale}
              base={base}
              pageCount={pageCount}
              render={visible.has(page)}
              highlight={highlight && highlight.page === page ? highlight.rects : null}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
});
