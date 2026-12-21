import { rememberReading } from "../reading";
import { hosted } from "../engine";
import { CardMaker } from "../study/CardMaker";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { Asked, Note, NoteColor, OutlineEntry, Quote, Source } from "../api/types";
import { useAppData } from "../AppData";
import type { PendingQuestion } from "../chat/ConversationView";
import { getDraft, setDraft } from "../chat/drafts";
import { documentState, errorText } from "../format";
import { Icon } from "../ui/Icon";
import { AskPanel, COLORS, NotesPanel, OverviewPanel } from "./ReaderPanels";
import { PdfView } from "./LazyPdfView";
import { DrawModeBar, RegionDialog, RegionToolbar, useRegionView } from "./RegionTools";
import { sameRegion, type PageRegion, type RegionSelection } from "./regions";
import type { DrawMode } from "./RegionLayer";
import type { CollectedMark, Highlight, Mark, PdfSelection, PdfViewHandle, ReadingSpot } from "./PdfView";
import { CollectionTray } from "../collect/Evidence";
import { asAsked, collect, describeCollected, findCollected, uncollect, useCollection } from "../collect/store";

const ZOOMS = [0.5, 0.67, 0.8, 1, 1.25, 1.5, 2, 3];
type Tab = "ask" | "notes" | "overview";
const PANEL_KEY = "rag-pdf.reader.panel";
const OUTLINE_KEY = "rag-pdf.reader.outline";

function useWide(query: string): boolean {
  const [wide, setWide] = useState(() => typeof window.matchMedia === "function" && window.matchMedia(query).matches);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return undefined;
    const list = window.matchMedia(query);
    const onChange = () => setWide(list.matches);
    list.addEventListener("change", onChange);
    return () => list.removeEventListener("change", onChange);
  }, [query]);
  return wide;
}

function stored(key: string, fallback: string): string {
  try { return window.localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}
function remember(key: string, value: string): void {
  try { window.localStorage.setItem(key, value); } catch { /* a preference only */ }
}

/** The reading workspace: the page in the middle, its outline on the left, and asking, notes and an overview on the right. */
export function ReaderScreen() {
  const { documentId = "" } = useParams<{ documentId: string }>();
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { documents, documentsLoaded, notify, status } = useAppData();
  const doc = documents.find((item) => item.id === documentId);
  const requestedPage = Math.max(1, Number(params.get("page")) || 1);
  const requestedNote = params.get("note");
  const [evidence, setEvidence] = useState<Highlight | null>(() => {
    const state = location.state as { highlight?: Highlight } | null;
    return state?.highlight && Array.isArray(state.highlight.rects) ? state.highlight : null;
  });
  useEffect(() => {
    const state = location.state as { highlight?: Highlight } | null;
    if (state?.highlight && Array.isArray(state.highlight.rects)) setEvidence(state.highlight);
  }, [location.state]);
  const [returnSpot, setReturnSpot] = useState<ReadingSpot | null>(null);
  const [filter, setFilter] = useState("");
  const [zoom, setZoom] = useState(() => {
    const value = Number(stored("rag-pdf.reader.zoom", "1"));
    return ZOOMS.includes(value) ? value : 1;
  });
  useEffect(() => remember("rag-pdf.reader.zoom", String(zoom)), [zoom]);
  const [pageCount, setPageCount] = useState(0);
  const [page, setPage] = useState(requestedPage);
  const [pageInput, setPageInput] = useState(String(requestedPage));
  const [textMode, setTextMode] = useState(false);
  const [pageText, setPageText] = useState<{ page: number; text: string } | { page: number; error: string } | null>(null);
  const [outline, setOutline] = useState<OutlineEntry[]>([]);
  // The outline starts open only where it can sit beside the page.
  const [outlineOpen, setOutlineOpen] = useState(() => stored(OUTLINE_KEY, "open") === "open"
    && !(typeof window.matchMedia === "function" && window.matchMedia("(max-width: 1200px)").matches));
  // On small screens the panel covers the page, so it starts closed there.
  const [tab, setTab] = useState<Tab | null>(() => {
    const saved = stored(PANEL_KEY, "ask");
    const small = typeof window.matchMedia === "function" && window.matchMedia("(max-width: 980px)").matches;
    return saved === "closed" || small ? null : saved as Tab;
  });
  const [notes, setNotes] = useState<Note[]>([]);
  const [focusedNote, setFocusedNote] = useState<string | null>(requestedNote);
  const [selection, setSelection] = useState<PdfSelection | null>(null);
  // Pictures and areas: the selected one, drawing mode, and the one shown enlarged.
  const [region, setRegion] = useState<RegionSelection | null>(null);
  const [cardSources, setCardSources] = useState<Quote[] | null>(null);
  const [editingRegion, setEditingRegion] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const [drawMode, setDrawMode] = useState<DrawMode>("box");
  const [adjusting, setAdjusting] = useState(false);
  const collection = useCollection();
  const [inspect, setInspect] = useState<RegionSelection | null>(null);
  const regionView = useRegionView(documentId, region);
  const pictures = useRef(new Map<number, Promise<PageRegion[]>>());
  // The attachment waiting in this document's Ask panel is kept while reading elsewhere.
  const [quote, setQuote] = useState<Asked | null>(() => getDraft(`reader:${documentId}`).quote);
  useEffect(() => { setDraft(`reader:${documentId}`, { quote }); }, [quote, documentId]);
  const [pending, setPending] = useState<PendingQuestion | null>(null);
  const [activeSource, setActiveSource] = useState<{ messageId: string; n: number } | null>(null);
  const view = useRef<PdfViewHandle>(null);
  const pendingId = useRef(0);
  // Outline, page and panel side by side only when the page keeps a readable width;
  // otherwise the outline opens over the page and closes after a choice.
  const roomy = useWide("(min-width: 1600px)");
  const [outlineOverlay, setOutlineOverlay] = useState(false);
  const docked = outlineOpen && (roomy || !tab);
  const showOutline = docked || outlineOverlay;

  const openTab = (value: Tab | null) => {
    setTab(value);
    if (typeof window.matchMedia !== "function" || !window.matchMedia("(max-width: 980px)").matches) remember(PANEL_KEY, value ?? "closed");
  };
  useEffect(() => { setPageInput(String(page)); }, [page]);
  // Home offers to continue from here; only once the document has loaded, so a bad link is never remembered.
  useEffect(() => { if (pageCount && documentId) rememberReading(documentId, Math.min(page, pageCount)); }, [documentId, page, pageCount]);
  const onPageChange = useCallback((value: number) => setPage(value), []);
  const onLoaded = useCallback((count: number) => setPageCount(count), []);

  const loadNotes = useCallback(async () => {
    try { setNotes(await api.notes({ document_id: documentId })); } catch { /* the panel keeps its last list */ }
  }, [documentId]);
  useEffect(() => { void loadNotes(); }, [loadNotes]);
  useEffect(() => {
    let active = true;
    api.outline(documentId).then((value) => { if (active) setOutline(value.outline); }).catch(() => undefined);
    return () => { active = false; };
  }, [documentId, doc?.outline_source, doc?.status]);

  // A note opened from elsewhere: show it in the notes panel and on its page.
  useEffect(() => {
    if (!requestedNote) return;
    setFocusedNote(requestedNote);
    openTab("notes");
  }, [requestedNote]);
  const notePositioned = useRef<string | null>(null);
  useEffect(() => {
    const note = notes.find((item) => item.id === requestedNote);
    if (!note?.page || notePositioned.current === note.id || !pageCount) return;
    notePositioned.current = note.id;
    window.setTimeout(() => view.current?.scrollToRect(note.page ?? 1, note.rects[0], "auto"), 60);
  }, [notes, requestedNote, pageCount]);

  useEffect(() => {
    if (!textMode) return;
    let active = true;
    setPageText(null);
    api.pageText(documentId, page)
      .then((value) => { if (active) setPageText(value); })
      .catch((error: unknown) => { if (active) setPageText({ page, error: errorText(error) }); });
    return () => { active = false; };
  }, [textMode, documentId, page]);

  const goTo = (target: number, rect?: number[], key = "") => {
    const clamped = Math.min(Math.max(1, target), pageCount || 1);
    setPage(clamped);
    // The address keeps the page; it carries no history state, so an earlier citation is not applied again.
    setParams({ page: String(clamped) }, { replace: true, state: null });
    if (!textMode) view.current?.jumpTo({ key, page: clamped, ...(rect ? { rect } : {}) });
  };
  const anchors = useMemo(() => outline.map((entry, index) => ({ key: String(index), page: entry.page, rect: entry.rect })), [outline]);
  const [currentAnchor, setCurrentAnchor] = useState<string | null>(null);
  const zoomIndex = ZOOMS.indexOf(zoom);

  const marks = useMemo<Mark[]>(() => notes.filter((note) => note.page && note.rects.length)
    .map((note) => ({ id: note.id, page: note.page ?? 1, rects: note.rects, color: note.color, active: note.id === focusedNote,
      figure: note.kind === "figure", shape: note.shape })), [notes, focusedNote]);
  const collected = useMemo<CollectedMark[]>(() => collection.map((item, index) => ({ key: item.key, n: index + 1, page: item.page,
    rects: item.rects, figure: item.kind === "figure", shape: item.shape, documentId: item.document_id }))
    .filter((item) => item.documentId === documentId), [collection, documentId]);

  const findPictures = useCallback((target: number) => {
    let found = pictures.current.get(target);
    if (!found) {
      found = api.regions(documentId, target);
      // A failed look-up (for example while the server restarts) is tried again later.
      found.catch(() => pictures.current.delete(target));
      pictures.current.set(target, found);
    }
    return found;
  }, [documentId]);
  /* The citation outline is a temporary focus. It is shown by choosing a citation, and dismissed by
   * choosing it again, Escape, a click on the page, selecting something else, choosing a heading or a
   * note, or switching conversation. Saved marks, collected selections and the current selection are
   * separate and never touched by it. */
  const cited = Boolean((location.state as { highlight?: Highlight } | null)?.highlight);
  const dismissCitation = useCallback(() => {
    setEvidence(null);
    setReturnSpot(null);
    setActiveSource(null);
    // Also out of the history entry, so a reload or Back does not bring it back.
    if (cited) navigate({ search: location.search }, { replace: true, state: null });
  }, [cited, navigate, location.search]);
  const dismissRef = useRef(dismissCitation);
  dismissRef.current = dismissCitation;
  const focused = evidence !== null;
  useEffect(() => {
    if (!focused) return undefined;
    const onKey = (event: KeyboardEvent) => {
      // Something nearer the pointer or keyboard (a menu, a dialog, stopping an answer) goes first.
      if (event.key !== "Escape" || event.defaultPrevented
        || (event.target instanceof HTMLElement && event.target.closest('dialog, [role="menu"], [role="dialog"]'))) return;
      dismissRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [focused]);
  const press = useRef<{ x: number; y: number } | null>(null);

  const selectRegion = useCallback((value: RegionSelection | null, editing = false) => {
    if (value) dismissRef.current();
    setRegion(value);
    setEditingRegion(Boolean(value) && editing);
    setDrawing(false);
    setAdjusting(false);
    if (value) setSelection(null);
  }, []);
  const title = doc?.title ?? "Document";
  const keep = useCallback((value: Quote) => {
    const refused = collect(value, title);
    if (refused) notify(refused, "error");
  }, [title, notify]);
  /** Ctrl + click on a picture or area: collect it, or take it out again. It is listed at once; its
   *  caption is filled in when it has been read. Collecting ends the temporary selection. */
  const collectRegion = useCallback((value: RegionSelection) => {
    const quote: Quote = { document_id: documentId, page: value.page, text: "", rects: [value.rect], kind: "figure",
      ...(value.shape ? { shape: value.shape } : {}) };
    dismissRef.current();
    setRegion(null);
    const existing = findCollected(quote);
    if (existing) { uncollect(existing.key); return; }
    const refused = collect(quote, title);
    if (refused) { notify(refused, "error"); return; }
    const added = findCollected(quote);
    if (added) {
      api.region(documentId, value.page, value.rect, 192, value.shape)
        .then((found) => describeCollected(added.key, found.caption)).catch(() => undefined);
    }
  }, [documentId, title, notify]);
  const onTextSelection = useCallback((value: PdfSelection | null) => {
    if (value) dismissRef.current();
    if (value?.collect) {
      keep({ document_id: documentId, page: value.page, text: value.text, rects: value.rects });
      window.getSelection()?.removeAllRanges();
      setSelection(null);
      return;
    }
    setSelection(value);
    if (value) setRegion(null);
  }, [documentId, keep]);
  const editRegion = useCallback(() => setEditingRegion(true), []);
  const regionControls = useMemo(() => ({ drawing: drawing ? drawMode : false as const, selected: region, onSelect: selectRegion,
    editing: editingRegion, onEdit: editRegion, find: findPictures, onCollect: collectRegion, onBusy: setAdjusting }),
    [drawing, drawMode, region, selectRegion, editingRegion, editRegion, findPictures, collectRegion]);
  // The selected area, if it is also in the collection.
  const regionCollected = region ? findCollected({ document_id: documentId, page: region.page, text: "", rects: [region.rect], kind: "figure",
    ...(region.shape ? { shape: region.shape } : {}) }, collection) : undefined;
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target;
      if (event.ctrlKey || event.metaKey || event.altKey || textMode
        || (target instanceof HTMLElement && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable
          || target.closest("dialog")))) return;
      if (event.key.toLowerCase() === "a") { event.preventDefault(); setDrawing((value) => !value); setRegion(null); }
      else if (event.key === "Escape" && drawing) { event.preventDefault(); setDrawing(false); }
      else if (event.key === "Enter" && drawing && !(target instanceof HTMLButtonElement)) {
        // The keyboard way to select an area: start with a box in the middle of the page, then move and size it with the arrows.
        event.preventDefault();
        const surface = document.querySelector(`[data-region-draw="${page}"]`)?.closest<HTMLElement>(".pdf-page");
        if (surface) surface.dispatchEvent(new CustomEvent("region-default", { bubbles: false }));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawing, textMode, page]);

  /** A highlight opens its note; a saved figure is selected again, with the same actions as when it was made. */
  const openMark = (id: string) => {
    setFocusedNote(id);
    const note = notes.find((item) => item.id === id);
    if (note?.kind === "figure" && note.page && note.rects[0]) {
      selectRegion({ page: note.page, rect: note.rects[0], ...(note.shape ? { shape: note.shape } : {}) });
    }
    else openTab("notes");
  };

  const savedFigure = region ? notes.find((note) => note.kind === "figure" && note.page && note.rects[0]
    && sameRegion({ page: note.page, rect: note.rects[0], shape: note.shape }, region)) : undefined;
  const saveFigure = async (color: NoteColor) => {
    if (!region) return null;
    try {
      const note = savedFigure ? await api.updateNote(savedFigure.id, { color })
        : await api.createNote({ kind: "figure", document_id: documentId, page: region.page, rects: [region.rect], color,
          ...(region.shape ? { shape: region.shape } : {}) });
      await loadNotes();
      if (!savedFigure) notify("Figure saved to your notebook.");
      return note;
    } catch (error) { notify(errorText(error), "error"); return null; }
  };
  const noteFigure = async () => {
    const note = savedFigure ?? await saveFigure("yellow");
    if (!note) return;
    setFocusedNote(note.id);
    openTab("notes");
  };
  const figureQuote = (value: RegionSelection, caption: string): Quote =>
    ({ document_id: documentId, page: value.page, text: caption, rects: [value.rect], kind: "figure",
      ...(value.shape ? { shape: value.shape } : {}) });
  const askAboutFigure = (value: Quote) => { setQuote(value); openTab("ask"); setRegion(null); };
  const askNow = (text: string, value: Quote) => {
    pendingId.current += 1;
    setPending({ id: pendingId.current, text, quote: value });
    openTab("ask");
    setRegion(null);
  };
  const explainFigure = (value: Quote) => askNow("Explain this figure.", value);

  const focusSource = useCallback((source: Source) => {
    if (source.document_id !== documentId) {
      navigate(`/documents/${source.document_id}?page=${source.page}`,
        { state: { highlight: { page: source.page, rects: source.rects, quote: source.text, figure: source.kind === "figure", shape: source.shape } } });
      return;
    }
    const highlight = { page: source.page, rects: source.rects, quote: source.text, figure: source.kind === "figure", shape: source.shape };
    const spot = view.current?.spot();
    if (spot) setReturnSpot(previous => previous ?? spot);
    setEvidence(highlight);
    setTextMode(false);
  }, [documentId, navigate]);

  const isFocused = (source: Source) => evidence !== null && source.document_id === documentId && evidence.page === source.page
    && JSON.stringify(evidence.rects) === JSON.stringify(source.rects);
  /** Show where something came from; asked for again, the outline is put away. */
  const showSource = (source: Source) => {
    if (isFocused(source) && activeSource === null) { dismissCitation(); return; }
    setActiveSource(null);
    focusSource(source);
  };
  const showCitation = (chip: { messageId: string; n: number }, source: Source) => {
    if (isFocused(source) && activeSource?.messageId === chip.messageId && activeSource.n === chip.n) { dismissCitation(); return; }
    setActiveSource(chip);
    focusSource(source);
  };

  const focusNote = (note: Note) => {
    if (focused) dismissCitation();
    setFocusedNote(note.id);
    if (note.page) goTo(note.page, note.rects[0]);
  };

  // -- selection actions -------------------------------------------------
  const selectionQuote = (value: PdfSelection): Quote => ({ document_id: documentId, page: value.page, text: value.text, rects: value.rects });
  const clearSelection = () => { window.getSelection()?.removeAllRanges(); setSelection(null); };
  const highlight = async (color: NoteColor, withNote = false) => {
    if (!selection) return;
    try {
      const note = await api.createNote({ kind: "highlight", document_id: documentId, page: selection.page, rects: selection.rects,
        quote: selection.text, color });
      clearSelection();
      await loadNotes();
      if (withNote) { setFocusedNote(note.id); openTab("notes"); }
    } catch (error) { notify(errorText(error), "error"); }
  };
  const askAbout = (value: Quote) => { setQuote(value); openTab("ask"); clearSelection(); };
  const explain = (value: Quote) => {
    pendingId.current += 1;
    setPending({ id: pendingId.current, text: "Explain the selected passage in plain language.", quote: value });
    openTab("ask");
    clearSelection();
  };
  /** Open where a collected selection came from, in this document or another. */
  const openSelection = (value: Quote) => showSource({ n: 0, document_id: value.document_id, document_title: "", page: value.page, text: value.text,
    rects: value.rects, cited: false, ...(value.kind ? { kind: value.kind } : {}), ...(value.shape ? { shape: value.shape } : {}) });
  const askCollected = (items: Quote[], question?: string) => {
    const asked = asAsked(items);
    if (!asked) return;
    setRegion(null);
    clearSelection();
    if (question) {
      // A quick question goes straight out; it is never also left in the message box.
      pendingId.current += 1;
      setPending({ id: pendingId.current, text: question, quote: asked });
    } else setQuote(asked);
    openTab("ask");
  };
  const askQuestion = (question: string) => {
    pendingId.current += 1;
    setPending({ id: pendingId.current, text: question, quote: null });
    openTab("ask");
  };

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
  // The entry at the reading line (the PDF view knows where each heading is), or by page in text mode.
  const section = textMode ? [...outline].reverse().find((entry) => entry.page <= page)
    : currentAnchor === null ? undefined : outline[Number(currentAnchor)];

  return (
    <div className={`reader${tab ? " reader--panel" : ""}${showOutline && outline.length ? " reader--outline" : ""}`}>
      <header className="reader__bar">
        <button type="button" className="icon-button" aria-label="Back" onClick={() => (hosted || window.history.length > 1 ? navigate(-1) : navigate("/library"))}>
          <Icon name="left" />
        </button>
        {outline.length ? (
          <button type="button" className={showOutline ? "icon-button icon-button--on" : "icon-button"} aria-pressed={showOutline} aria-label="Outline"
            data-tip="Outline" onClick={() => {
              if (!roomy && tab) { setOutlineOverlay((value) => !value); return; }
              setOutlineOpen((value) => { remember(OUTLINE_KEY, value ? "closed" : "open"); return !value; });
            }}>
            <Icon name="outline" />
          </button>
        ) : null}
        <div className="document__title">
          <h1>{doc?.title ?? "Document"}</h1>
          {state && state.tone !== "ready" ? <span className={`status-text status-text--${state.tone}`}>{state.label}</span>
            : section ? <span className="document__section">{section.title}</span> : null}
        </div>
          {focused && returnSpot && !textMode && (
            <button type="button" className="button reader-return" onClick={() => {
              view.current?.restore(returnSpot);
              dismissCitation();
            }}><Icon name="left" size={15} />Return to page {returnSpot.page}</button>
          )}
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
          <button type="button" className={drawing ? "icon-button icon-button--on" : "icon-button"} aria-pressed={drawing} aria-label="Select an area"
            data-tip={drawing ? "Drag on the page (Esc to cancel)" : "Select an area (A)"} disabled={textMode}
            onClick={() => { setDrawing((value) => !value); setRegion(null); setAdjusting(false); window.getSelection()?.removeAllRanges(); setSelection(null); }}>
            <Icon name="crop" />
          </button>
          <button type="button" className={textMode ? "icon-button icon-button--on" : "icon-button"} aria-pressed={textMode} aria-label="Page text"
            data-tip="Page text, as it is searched" onClick={() => setTextMode((value) => !value)}><Icon name="text" /></button>
          <div className="toggle" role="group" aria-label="Side panel">
            {(["ask", "notes", "overview"] as Tab[]).map((value) => (
              <button key={value} type="button" className={tab === value ? "toggle__item toggle__item--on" : "toggle__item"} aria-pressed={tab === value}
                onClick={() => openTab(tab === value ? null : value)}>
                <Icon name={value === "ask" ? "chat" : value === "notes" ? "note" : "bulb"} size={15} />
                <span>{value === "ask" ? "Ask" : value === "notes" ? `Notes${notes.length ? ` ${notes.length}` : ""}` : "Overview"}</span>
              </button>
            ))}
          </div>
        </div>
      </header>

      <div className="reader__body">
        {showOutline && outline.length ? (
          <nav className={docked ? "reader__outline" : "reader__outline reader__outline--overlay"} aria-label="Outline"
            onKeyDown={(event) => { if (event.key === "Escape") setOutlineOverlay(false); }}>
            <h2 className="panel-heading">Contents</h2>
            {outline.length >= 10 && <input type="search" className="outline-filter" placeholder="Find a heading"
              aria-label="Find a heading" value={filter} onChange={event => setFilter(event.target.value)}
              onKeyDown={event => { if (event.key === "Escape" && filter) { event.stopPropagation(); setFilter(""); } }} />}
            <ol>
              {outline.map((entry, index) => !entry.title.toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase()) ? null : (
                <li key={`${entry.page}-${index}`}>
                  <button type="button" className={`outline-item outline-item--${entry.level}${section === entry ? " outline-item--current" : ""}`}
                    aria-current={section === entry ? "location" : undefined} onClick={() => { if (focused) dismissCitation(); goTo(entry.page, entry.rect, String(index)); if (!docked) setOutlineOverlay(false); }}>
                    <span className="outline-item__title">{entry.title}</span>
                    <span className="outline-item__page">{entry.page}</span>
                  </button>
                </li>
              ))}
            </ol>
          </nav>
        ) : null}

        <div className="reader__doc">
          <div className="document__pdf" hidden={textMode}
            onPointerDownCapture={(event) => {
              press.current = event.button === 0 && event.target instanceof Element && event.target.closest(".pdf-page")
                ? { x: event.clientX, y: event.clientY } : null;
            }}
            onPointerUpCapture={(event) => {
              const start = press.current;
              press.current = null;
              // A plain click on the page, not a drag.
              if (focused && start && Math.hypot(event.clientX - start.x, event.clientY - start.y) <= 4) dismissCitation();
            }}>
            <PdfView ref={view} url={api.fileUrl(documentId)} zoom={zoom} highlight={evidence} initialPage={evidence?.page ?? requestedPage}
              onLoaded={onLoaded} onPageChange={onPageChange} label={doc ? `${doc.title}, PDF` : "PDF"}
              marks={marks} onMarkClick={openMark} onSelection={onTextSelection}
              regions={regionControls} collected={collected} anchors={anchors} onAnchor={setCurrentAnchor} />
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
          {pageCount > 1 && !textMode ? (
            <DocumentMap pageCount={pageCount} page={page} notes={notes} evidence={evidence} onGo={goTo} />
          ) : null}
          {drawing && !textMode ? <DrawModeBar mode={drawMode} onMode={setDrawMode} onCancel={() => setDrawing(false)} /> : null}
          {!textMode ? <CollectionTray onAsk={askCollected} onOpen={openSelection} /> : null}
          {region && !textMode && !drawing && !adjusting ? (
            <RegionToolbar documentId={documentId} selection={region} view={regionView} savedColor={savedFigure?.color ?? null}
              onSave={(color) => void saveFigure(color)} onNote={() => void noteFigure()}
              onCard={() => { setCardSources([figureQuote(region, regionView?.caption ?? "")]); setRegion(null); }}
              onAsk={() => askAboutFigure(figureQuote(region, regionView?.caption ?? ""))}
              onExplain={() => explainFigure(figureQuote(region, regionView?.caption ?? ""))}
              onSimilar={status?.retrieval?.pixel_search && status.retrieval.unasked_pictures
                ? () => askNow("Find similar pictures.", figureQuote(region, regionView?.caption ?? "")) : undefined}
              onAskText={() => { const words = regionView?.text || regionView?.caption; if (words) askAbout({ document_id: documentId, page: region.page, text: words.slice(0, 4000), rects: [region.rect] }); setRegion(null); }}
              onInspect={() => setInspect(region)} onClose={() => setRegion(null)}
              collected={regionCollected !== undefined} editing={editingRegion} onEditing={setEditingRegion}
              onCollect={() => {
                if (regionCollected) uncollect(regionCollected.key);
                else { keep(figureQuote(region, regionView?.caption ?? "")); setRegion(null); }
              }}
              onRectangle={() => { setRegion({ page: region.page, rect: region.rect }); setEditingRegion(true); }} />
          ) : null}
          <RegionDialog documentId={documentId} title={doc?.title ?? "Document"} selection={inspect}
            caption={inspect === region ? regionView?.caption ?? "" : ""} onClose={() => setInspect(null)} />
          {selection && !textMode ? (
            <SelectionToolbar selection={selection} onHighlight={(color) => void highlight(color)} onNote={() => void highlight("yellow", true)}
              onAsk={() => askAbout(selectionQuote(selection))} onExplain={() => explain(selectionQuote(selection))}
              onCollect={() => { keep(selectionQuote(selection)); clearSelection(); }}
              onCard={() => { setCardSources([selectionQuote(selection)]); clearSelection(); }}
              onCopy={async () => { try { await navigator.clipboard.writeText(selection.text); notify("Copied."); } catch { /* clipboard blocked */ } clearSelection(); }} />
          ) : null}
        </div>

        {tab && doc ? (
          <aside className="reader__panel" aria-label={tab === "ask" ? "Ask about this document" : tab === "notes" ? "Notes" : "Overview"}>
            <div className="reader__panel-head">
              <h2>{tab === "ask" ? "Ask" : tab === "notes" ? "Notes" : "Overview"}</h2>
              <button type="button" className="icon-button icon-button--small" aria-label="Close panel" onClick={() => openTab(null)}><Icon name="close" size={15} /></button>
            </div>
            <div className="reader__panel-body" hidden={tab !== "ask"}>
              <AskPanel document={doc} quote={quote} onQuoteChange={setQuote} onOpenQuote={openSelection} pending={pending}
                onPendingSent={(id) => setPending((current) => (current?.id === id ? null : current))} onCitation={showCitation}
                onSwitchConversation={() => { if (focused) dismissCitation(); }} activeSource={activeSource} />
            </div>
            {tab === "notes" ? (
              <div className="reader__panel-body">
                <NotesPanel document={doc} notes={notes} focused={focusedNote} onFocus={focusNote} onChanged={() => void loadNotes()}
                  onAsk={(note) => (note.kind === "figure"
                    ? askAboutFigure({ document_id: documentId, page: note.page ?? 1, text: note.quote, rects: note.rects.slice(0, 1), kind: "figure",
                      ...(note.shape ? { shape: note.shape } : {}) })
                    : askAbout({ document_id: documentId, page: note.page ?? 1, text: note.quote, rects: note.rects }))} />
              </div>
            ) : null}
            {tab === "overview" ? (
              <div className="reader__panel-body">
                <OverviewPanel document={doc} onOpenSource={showSource} onAsk={askQuestion} />
              </div>
            ) : null}
          </aside>
        ) : null}
      </div>
      <CardMaker sources={cardSources} onClose={() => setCardSources(null)} />
    </div>
  );
}

function SelectionToolbar({ selection, onHighlight, onNote, onAsk, onExplain, onCopy, onCollect, onCard }: {
  selection: PdfSelection; onHighlight: (color: NoteColor) => void; onNote: () => void; onAsk: () => void; onExplain: () => void; onCopy: () => void;
  onCollect: () => void; onCard: () => void;
}) {
  const width = 404;
  const left = Math.min(Math.max(8, (selection.anchor.left + selection.anchor.right) / 2 - width / 2), window.innerWidth - width - 8);
  const above = selection.anchor.top > 70;
  const top = above ? selection.anchor.top - 48 : selection.anchor.bottom + 8;
  return (
    <div className="selection-bar" role="toolbar" aria-label="Selected text" style={{ left, top }} onMouseDown={(event) => event.preventDefault()}>
      <span className="selection-bar__colors">
        {COLORS.map((color) => (
          <button key={color.value} type="button" className={`swatch swatch--${color.value}`} aria-label={`Highlight ${color.label.toLowerCase()}`}
            data-tip={`Highlight ${color.label.toLowerCase()}`} onClick={() => onHighlight(color.value)} />
        ))}
      </span>
      <span className="selection-bar__divider" aria-hidden="true" />
      <button type="button" className="icon-button icon-button--small" onClick={onNote} aria-label="Note" data-tip="Highlight with a note"><Icon name="note" size={15} /></button>
      <button type="button" className="selection-bar__action" onClick={onAsk}><Icon name="chat" size={15} />Ask</button>
      <button type="button" className="selection-bar__action" onClick={onExplain}><Icon name="bulb" size={15} />Explain</button>
      <button type="button" className="selection-bar__action" onClick={onCollect} aria-label="Add to collection"
        data-tip="Collect, to ask about several at once (Ctrl while selecting)"><Icon name="plus" size={15} />Collect</button>
      <button type="button" className="icon-button icon-button--small" onClick={onCard} aria-label="Make a flashcard" data-tip="Make a flashcard"><Icon name="cards" size={15} /></button>
      <button type="button" className="icon-button icon-button--small" onClick={onCopy} aria-label="Copy" data-tip="Copy"><Icon name="copy" size={15} /></button>
    </div>
  );
}

/** Where things are in the document: notes and the current evidence, by page. Click to go there. */
function DocumentMap({ pageCount, page, notes, evidence, onGo }: {
  pageCount: number; page: number; notes: Note[]; evidence: Highlight | null; onGo: (page: number, rect?: number[]) => void;
}) {
  const position = (value: number) => `${((value - 0.5) / pageCount) * 100}%`;
  const byPage = new Map<number, Note[]>();
  for (const note of notes) if (note.page) byPage.set(note.page, [...(byPage.get(note.page) ?? []), note]);
  return (
    <div className="doc-map" aria-label="Document map">
      <div className="doc-map__track" onClick={(event) => {
        const bounds = event.currentTarget.getBoundingClientRect();
        onGo(Math.min(pageCount, Math.max(1, Math.ceil(((event.clientY - bounds.top) / bounds.height) * pageCount))));
      }}>
        <span className="doc-map__view" style={{ top: position(page), height: `${Math.max(1.5, 100 / pageCount)}%` }} />
        {[...byPage.entries()].map(([notePage, items]) => (
          <button key={notePage} type="button" className={`doc-map__tick doc-map__tick--${items[0]?.color ?? "yellow"}`} style={{ top: position(notePage) }}
            aria-label={`${items.length} ${items.length === 1 ? "note" : "notes"} on page ${notePage}`} title={`Page ${notePage}: ${items.length} ${items.length === 1 ? "note" : "notes"}`}
            onClick={(event) => { event.stopPropagation(); onGo(notePage, items[0]?.rects[0]); }} />
        ))}
        {evidence ? (
          <button type="button" className="doc-map__tick doc-map__tick--evidence" style={{ top: position(evidence.page) }}
            aria-label={`Cited passage on page ${evidence.page}`} title={`Cited passage, page ${evidence.page}`}
            onClick={(event) => { event.stopPropagation(); onGo(evidence.page, evidence.rects[0]); }} />
        ) : null}
      </div>
    </div>
  );
}
