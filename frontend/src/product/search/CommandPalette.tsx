import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { SearchResults } from "../api/types";
import { useAppData } from "../AppData";
import { formatDate } from "../format";
import { useTheme } from "../theme";
import { Icon, type IconName } from "../ui/Icon";
import { highlight, snippet } from "./highlight";
import { closePalette, openPalette, usePalette } from "./palette";

interface Item {
  id: string;
  section: string;
  icon: IconName;
  title: ReactNode;
  detail?: ReactNode;
  meta?: string | undefined;
  run: () => void;
}

/** Ctrl/⌘ K: jump anywhere, run an action, or search everything. */
export function CommandPalette() {
  const { open, query: initial, nonce } = usePalette();
  const navigate = useNavigate();
  const { conversations, documents, uploadFiles } = useAppData();
  const [, setTheme] = useTheme();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResults | null>(null);
  const [searching, setSearching] = useState(false);
  const [active, setActive] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (open) closePalette(); else openPalette();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) {
      setQuery(initial);
      setResults(null);
      setActive(0);
      if (typeof element.showModal === "function") element.showModal(); else element.setAttribute("open", "");
      window.setTimeout(() => input.current?.focus(), 0);
    } else if (!open && element.open) {
      if (typeof element.close === "function") element.close(); else element.removeAttribute("open");
    }
  }, [open, nonce, initial]);

  // Search the server after a short pause in typing.
  useEffect(() => {
    const text = query.trim();
    if (!open || text.length < 2) { setResults(null); setSearching(false); return undefined; }
    const controller = new AbortController();
    setSearching(true);
    const timer = window.setTimeout(() => {
      api.search(text, "all", controller.signal, true)
        .then((value) => { setResults(value); setActive(0); })
        .catch(() => undefined)
        .finally(() => { if (!controller.signal.aborted) setSearching(false); });
    }, 220);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [query, open]);

  const go = (path: string, state?: unknown) => () => { closePalette(); navigate(path, state ? { state } : undefined); };

  const items = useMemo<Item[]>(() => {
    const needle = query.trim().toLowerCase();
    const allActions: Item[] = [
      { id: "new", section: "Actions", icon: "plus", title: "New chat", run: go("/", { fresh: Date.now() }) },
      { id: "upload", section: "Actions", icon: "upload", title: "Upload PDFs", run: () => { fileInput.current?.click(); } },
      { id: "library", section: "Actions", icon: "library", title: "Open library", run: go("/library") },
      { id: "notebook", section: "Actions", icon: "note", title: "Open notebook", run: go("/notebook") },
      { id: "study", section: "Actions", icon: "cards", title: "Study flashcards", run: go("/study") },
      { id: "compare", section: "Actions", icon: "table", title: "Compare documents", run: go("/compare") },
      { id: "settings", section: "Actions", icon: "settings", title: "Settings", run: go("/settings") },
      { id: "theme-dark", section: "Actions", icon: "layers", title: "Use dark theme", run: () => { setTheme("dark"); closePalette(); } },
      { id: "theme-light", section: "Actions", icon: "layers", title: "Use light theme", run: () => { setTheme("light"); closePalette(); } },
    ];
    const actions = allActions.filter((item) => !needle || String(item.title).toLowerCase().includes(needle));
    const docs = (results?.documents ?? documents.filter((doc) => !needle || doc.title.toLowerCase().includes(needle)))
      .slice(0, needle ? 5 : 4)
      .map<Item>((doc) => ({ id: `doc-${doc.id}`, section: "Documents", icon: "file", title: highlight(doc.title, results?.terms ?? [needle]),
        meta: doc.page_count ? `${doc.page_count} pages` : undefined, run: go(`/documents/${doc.id}`) }));
    const conversationItems = (results?.conversations ?? conversations.filter((item) => !needle || item.title.toLowerCase().includes(needle))
      .map((item) => ({ id: item.id, title: item.title, updated_at: item.updated_at, snippet: null as string | null })))
      .slice(0, needle ? 5 : 4)
      .map<Item>((item) => ({ id: `conv-${item.id}`, section: "Conversations", icon: "chat", title: highlight(item.title, results?.terms ?? [needle]),
        ...(item.snippet ? { detail: highlight(item.snippet, results?.terms ?? []) } : {}),
        meta: formatDate(item.updated_at), run: go(`/c/${item.id}`) }));
    const passages = (results?.passages ?? []).slice(0, 6).map<Item>((hit) => ({
      id: `passage-${hit.chunk_id}`, section: "Passages", icon: "text",
      title: <>{hit.document_title}<span className="palette__page"> · p. {hit.page}</span></>,
      detail: highlight(snippet(hit.text, results?.terms ?? []), results?.terms ?? []),
      meta: hit.match === "meaning" ? "similar meaning" : undefined,
      run: go(`/documents/${hit.document_id}?page=${hit.page}`, { highlight: { page: hit.page, rects: hit.rects } }),
    }));
    const notes = (results?.notes ?? []).slice(0, 4).map<Item>((note) => ({
      id: `note-${note.id}`, section: "Notes", icon: "note", title: highlight(snippet(note.quote || note.body, results?.terms ?? [], 120), results?.terms ?? []),
      meta: note.document_title ?? undefined,
      run: note.document_id ? go(`/documents/${note.document_id}?page=${note.page ?? 1}&note=${note.id}`) : go("/notebook"),
    }));
    const ordered = needle ? [...passages, ...docs, ...conversationItems, ...notes, ...actions] : [...actions.slice(0, 7), ...conversationItems, ...docs];
    if (needle.length >= 2) {
      ordered.push({ id: "all", section: "Search", icon: "search", title: <>See all results for “{query.trim()}”</>,
        run: go(`/search?q=${encodeURIComponent(query.trim())}`) });
    }
    return ordered;
    // `go` is recreated each render but only closes over navigate.
  }, [query, results, documents, conversations]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown") { event.preventDefault(); setActive((value) => Math.min(items.length - 1, value + 1)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setActive((value) => Math.max(0, value - 1)); }
    else if (event.key === "Enter") { event.preventDefault(); items[active]?.run(); }
  };

  let lastSection = "";
  return (
    <dialog ref={dialog} className="palette" aria-label="Search and commands" onCancel={(event) => { event.preventDefault(); closePalette(); }}
      onClick={(event) => { if (event.target === dialog.current) closePalette(); }}>
      {open ? (
        <div className="palette__body" onKeyDown={onKeyDown}>
          <div className="palette__input">
            <Icon name="search" size={18} />
            <input ref={input} value={query} onChange={(event) => setQuery(event.target.value)} role="combobox" aria-expanded="true"
              aria-controls="palette-list" aria-activedescendant={items[active] ? `palette-${items[active]?.id}` : undefined}
              aria-label="Search documents, passages, conversations and notes" placeholder="Search passages, documents, conversations, notes…" />
            {searching ? <span className="spinner spinner--small" aria-label="Searching" /> : null}
            <kbd className="palette__esc">Esc</kbd>
          </div>
          <ul className="palette__list" id="palette-list" role="listbox" ref={list} aria-label="Results">
            {items.map((item, index) => {
              const header = item.section !== lastSection ? item.section : null;
              lastSection = item.section;
              return (
                <li key={item.id} role="presentation">
                  {header ? <div className="palette__section" role="presentation">{header}</div> : null}
                  <div id={`palette-${item.id}`} role="option" aria-selected={index === active} data-index={index}
                    className={index === active ? "palette__item palette__item--active" : "palette__item"}
                    onMouseMove={() => { if (index !== active) setActive(index); }} onClick={item.run}>
                    <Icon name={item.icon} size={16} />
                    <span className="palette__main">
                      <span className="palette__title">{item.title}</span>
                      {item.detail ? <span className="palette__detail">{item.detail}</span> : null}
                    </span>
                    {item.meta ? <span className="palette__meta">{item.meta}</span> : null}
                  </div>
                </li>
              );
            })}
            {query.trim().length >= 2 && results && !searching && items.length <= 1 ? (
              <li className="palette__empty" role="presentation">Nothing matches “{query.trim()}”.</li>
            ) : null}
          </ul>
          <div className="palette__foot" aria-hidden="true">
            <span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span>
            {results && !results.semantic && results.passages.length ? <span className="palette__note">Matching wording only (Ollama unavailable)</span> : null}
          </div>
          <input ref={fileInput} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(event) => {
            const files = Array.from(event.target.files ?? []);
            event.target.value = "";
            closePalette();
            if (files.length) { void uploadFiles(files); navigate("/library"); }
          }} />
        </div>
      ) : null}
    </dialog>
  );
}
