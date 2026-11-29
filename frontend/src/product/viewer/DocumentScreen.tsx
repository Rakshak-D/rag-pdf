import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useAppData } from "../AppData";
import { documentState, errorText } from "../format";
import { Icon } from "../ui/Icon";
import { PdfView, type Highlight, type PdfViewHandle } from "./PdfView";

const ZOOMS = [0.5, 0.67, 0.8, 1, 1.25, 1.5, 2, 3];

export function DocumentScreen() {
  const { documentId = "" } = useParams<{ documentId: string }>();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { documents, documentsLoaded } = useAppData();
  const doc = documents.find((item) => item.id === documentId);
  const requestedPage = Math.max(1, Number(params.get("page")) || 1);
  const highlight = useMemo<Highlight | null>(() => {
    const state = location.state as { highlight?: Highlight } | null;
    return state?.highlight && Array.isArray(state.highlight.rects) ? state.highlight : null;
  }, [location.state]);
  const [zoom, setZoom] = useState(1);
  const [pageCount, setPageCount] = useState(0);
  const [page, setPage] = useState(requestedPage);
  const [pageInput, setPageInput] = useState(String(requestedPage));
  const [textMode, setTextMode] = useState(false);
  const [pageText, setPageText] = useState<{ page: number; text: string } | { page: number; error: string } | null>(null);
  const view = useRef<PdfViewHandle>(null);

  useEffect(() => { setPageInput(String(page)); }, [page]);
  const onPageChange = useCallback((value: number) => setPage(value), []);
  const onLoaded = useCallback((count: number) => setPageCount(count), []);

  useEffect(() => {
    if (!textMode) return;
    let active = true;
    setPageText(null);
    api.pageText(documentId, page)
      .then((value) => { if (active) setPageText(value); })
      .catch((error: unknown) => { if (active) setPageText({ page, error: errorText(error) }); });
    return () => { active = false; };
  }, [textMode, documentId, page]);

  const goTo = (target: number) => {
    const clamped = Math.min(Math.max(1, target), pageCount || 1);
    setPage(clamped);
    setParams({ page: String(clamped) }, { replace: true, state: location.state });
    if (!textMode) view.current?.scrollToPage(clamped);
  };
  const zoomIndex = ZOOMS.indexOf(zoom);

  if (documentsLoaded && !doc) {
    return (
      <div className="document document--missing">
        <h1>Document not found</h1>
        <p>This document is no longer in your library.</p>
        <Link className="button" to="/library">Go to Library</Link>
      </div>
    );
  }
  const state = doc ? documentState(doc) : null;

  return (
    <div className="document">
      <header className="document__bar">
        <button type="button" className="icon-button" aria-label="Back" onClick={() => (window.history.length > 1 ? navigate(-1) : navigate("/library"))}>
          <Icon name="left" />
        </button>
        <div className="document__title">
          <h1>{doc?.title ?? "Document"}</h1>
          {state && state.tone !== "ready" ? <span className={`status-text status-text--${state.tone}`}>{state.label}</span> : null}
        </div>
        <div className="document__tools">
          <form className="page-jump" onSubmit={(event) => { event.preventDefault(); goTo(Number(pageInput)); }}>
            <label className="visually-hidden" htmlFor="page-input">Page number</label>
            <input id="page-input" inputMode="numeric" value={pageInput} onChange={(event) => setPageInput(event.target.value.replace(/[^0-9]/g, ""))}
              onBlur={() => setPageInput(String(page))} />
            <span>of {pageCount || "…"}</span>
          </form>
          <button type="button" className="icon-button" aria-label="Previous page" disabled={page <= 1} onClick={() => goTo(page - 1)}><Icon name="left" /></button>
          <button type="button" className="icon-button" aria-label="Next page" disabled={!pageCount || page >= pageCount} onClick={() => goTo(page + 1)}><Icon name="right" /></button>
          <span className="toolbar-divider" aria-hidden="true" />
          <button type="button" className="icon-button" aria-label="Zoom out" disabled={textMode || zoomIndex <= 0} onClick={() => setZoom(ZOOMS[zoomIndex - 1] ?? zoom)}><Icon name="zoomOut" /></button>
          <button type="button" className="zoom-label" onClick={() => setZoom(1)} disabled={textMode} aria-label="Fit to width">{Math.round(zoom * 100)}%</button>
          <button type="button" className="icon-button" aria-label="Zoom in" disabled={textMode || zoomIndex >= ZOOMS.length - 1} onClick={() => setZoom(ZOOMS[zoomIndex + 1] ?? zoom)}><Icon name="zoomIn" /></button>
          <span className="toolbar-divider" aria-hidden="true" />
          <button type="button" className={textMode ? "button button--small button--selected" : "button button--small button--ghost"} aria-pressed={textMode}
            onClick={() => setTextMode((value) => !value)}><Icon name="text" size={15} />Page text</button>
          {doc ? <button type="button" className="button button--small" onClick={() => navigate("/", { state: { attach: [doc.id] } })}>
            <Icon name="chat" size={15} />Ask about this</button> : null}
        </div>
      </header>
      <div className="document__body">
        <div className="document__pdf" hidden={textMode}>
          <PdfView ref={view} url={api.fileUrl(documentId)} zoom={zoom} highlight={highlight} initialPage={highlight?.page ?? requestedPage}
            onLoaded={onLoaded} onPageChange={onPageChange} label={doc ? `${doc.title}, PDF` : "PDF"} />
        </div>
        {textMode ? (
          <article className="page-text" aria-live="polite">
            <h2>Page {page}</h2>
            {pageText === null ? <p role="status">Loading page text…</p>
              : "error" in pageText ? <p>{doc?.chunk_count === 0 ? "This page has no extractable text." : pageText.error}</p>
                : pageText.text ? pageText.text.split("\n\n").map((paragraph, index) => <p key={index}>{paragraph}</p>)
                  : <p>This page has no extractable text.</p>}
            <p className="page-text__note">Text in reading order, as RAG-PDF searches it.</p>
          </article>
        ) : null}
      </div>
    </div>
  );
}
