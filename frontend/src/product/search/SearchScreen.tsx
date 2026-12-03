import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { PassageResult, SearchResults } from "../api/types";
import { errorText, formatDate } from "../format";
import { Icon } from "../ui/Icon";
import { PdfView } from "../viewer/LazyPdfView";
import { highlight, snippet } from "./highlight";

/** Full results for a search, with the original page of the selected passage beside them. */
export function SearchScreen() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const query = params.get("q") ?? "";
  const [text, setText] = useState(query);
  const [results, setResults] = useState<SearchResults | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<PassageResult | null>(null);

  useEffect(() => { setText(query); }, [query]);
  useEffect(() => {
    if (!query.trim()) { setResults(null); return undefined; }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    api.search(query, "all", controller.signal)
      .then((value) => { setResults(value); setSelected(value.passages[0] ?? null); })
      .catch((failure: unknown) => { if (!controller.signal.aborted) setError(errorText(failure)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [query]);

  const grouped = useMemo(() => {
    const groups = new Map<string, { title: string; hits: PassageResult[] }>();
    for (const hit of results?.passages ?? []) {
      const group = groups.get(hit.document_id) ?? { title: hit.document_title, hits: [] };
      group.hits.push(hit);
      groups.set(hit.document_id, group);
    }
    return [...groups.entries()];
  }, [results]);
  const terms = results?.terms ?? [];
  const highlightFor = useMemo(() => (selected ? { page: selected.page, rects: selected.rects } : null), [selected]);

  return (
    <div className="screen search-screen">
      <header className="head search-screen__head">
        <h1 className="visually-hidden">Search</h1>
        <form className="search-screen__form" onSubmit={(event) => { event.preventDefault(); setParams(text.trim() ? { q: text.trim() } : {}); }}>
          <label className="search-field search-field--large">
            <Icon name="search" size={18} />
            <span className="visually-hidden">Search</span>
            <input type="search" value={text} onChange={(event) => setText(event.target.value)} placeholder="Search everything you keep" autoFocus />
          </label>
        </form>
      </header>
      <div className="search-screen__body">
        <div className="search-screen__results">
          {loading ? <p className="muted-state" role="status"><span className="spinner" aria-hidden="true" />Searching…</p> : null}
          {error ? <p className="muted-state" role="alert">{error}</p> : null}
          {!query.trim() ? <p className="muted-state">Passages are matched by wording and meaning; conversations and notes by wording.</p> : null}
          {results && !loading ? (
            <>
              <p className="search-screen__summary">
                {results.passages.length} {results.passages.length === 1 ? "passage" : "passages"}
                {results.semantic ? " · matched by wording and meaning" : " · matched by wording (Ollama is unavailable for meaning)"}
              </p>
              {grouped.map(([documentId, group]) => (
                <section key={documentId} className="result-group" aria-label={group.title}>
                  <h2 className="result-group__title"><Link to={`/documents/${documentId}`}>{group.title}</Link></h2>
                  <ul>
                    {group.hits.map((hit) => (
                      <li key={hit.chunk_id}>
                        <button type="button" className={selected?.chunk_id === hit.chunk_id ? "result result--active" : "result"}
                          onClick={() => setSelected(hit)} onDoubleClick={() => navigate(`/documents/${hit.document_id}?page=${hit.page}`,
                            { state: { highlight: { page: hit.page, rects: hit.rects } } })}>
                          <span className="result__page">p. {hit.page}</span>
                          <span className="result__text">{highlight(snippet(hit.text, terms, 320), terms)}</span>
                          {hit.match === "meaning" ? <span className="result__match">similar meaning</span> : null}
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
              {results.conversations.length ? (
                <section className="result-group" aria-label="Conversations">
                  <h2 className="result-group__title">Conversations</h2>
                  <ul>
                    {results.conversations.map((item) => (
                      <li key={item.id}>
                        <Link className="result" to={`/c/${item.id}`}>
                          <span className="result__page"><Icon name="chat" size={14} /></span>
                          <span className="result__text"><strong>{highlight(item.title, terms)}</strong>{item.snippet ? <> · {highlight(item.snippet, terms)}</> : null}</span>
                          <span className="result__match">{formatDate(item.updated_at)}</span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {results.notes.length ? (
                <section className="result-group" aria-label="Notes">
                  <h2 className="result-group__title">Notes</h2>
                  <ul>
                    {results.notes.map((note) => (
                      <li key={note.id}>
                        <Link className="result" to={note.document_id ? `/documents/${note.document_id}?page=${note.page ?? 1}&note=${note.id}` : "/notebook"}>
                          <span className="result__page"><Icon name="note" size={14} /></span>
                          <span className="result__text">{highlight(snippet(note.quote || note.body, terms, 260), terms)}</span>
                          <span className="result__match">{note.document_title ?? ""}</span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {!results.passages.length && !results.conversations.length && !results.notes.length ? (
                <p className="muted-state">Nothing matches “{query}”.</p>
              ) : null}
            </>
          ) : null}
        </div>
        <aside className="search-screen__preview" aria-label="Page preview">
          {selected ? (
            <>
              <div className="search-screen__preview-bar">
                <span>{selected.document_title} · page {selected.page}</span>
                <Link className="link-button" to={`/documents/${selected.document_id}?page=${selected.page}`}
                  state={{ highlight: { page: selected.page, rects: selected.rects } }}>Open in reader <Icon name="external" size={14} /></Link>
              </div>
              <div className="search-screen__pdf">
                <PdfView key={selected.document_id} url={api.fileUrl(selected.document_id)} zoom={1} highlight={highlightFor}
                  initialPage={selected.page} label={`${selected.document_title}, page ${selected.page}`} />
              </div>
            </>
          ) : <p className="muted-state">Choose a passage to see it on its page.</p>}
        </aside>
      </div>
    </div>
  );
}
