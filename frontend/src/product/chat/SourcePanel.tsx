import { useEffect, useMemo, useRef } from "react";
import { Link } from "react-router-dom";
import type { LibraryDocument, Source } from "../api/types";
import { api } from "../api/client";
import { Icon } from "../ui/Icon";
import { PdfView } from "../viewer/PdfView";

interface SourcePanelProps {
  source: Source;
  sources: Source[];
  documents: LibraryDocument[];
  onSelect: (source: Source) => void;
  onClose: () => void;
}

export function SourcePanel({ source, sources, documents, onSelect, onClose }: SourcePanelProps) {
  const heading = useRef<HTMLHeadingElement>(null);
  const opener = useRef<Element | null>(null);
  useEffect(() => {
    opener.current = document.activeElement;
    heading.current?.focus();
    return () => {
      // Return focus to the citation or source button that opened the panel.
      if (opener.current instanceof HTMLElement && opener.current.isConnected) opener.current.focus();
    };
  }, []);
  useEffect(() => { heading.current?.focus(); }, [source.n]);

  const exists = documents.some((doc) => doc.id === source.document_id);
  const position = sources.findIndex((item) => item.n === source.n);
  const highlight = useMemo(() => ({ page: source.page, rects: source.rects }), [source.page, source.rects]);

  return (
    <aside className="source-panel" aria-labelledby="source-panel-title" onKeyDown={(event) => { if (event.key === "Escape") onClose(); }}>
      <header className="source-panel__header">
        <div className="source-panel__heading">
          <h2 id="source-panel-title" ref={heading} tabIndex={-1}>
            <span className="source__n">{source.n}</span>
            <span className="source-panel__title">{source.document_title}</span>
          </h2>
          <p className="source-panel__meta">Page {source.page}{source.cited ? " · cited in the answer" : " · searched, not cited"}</p>
        </div>
        <div className="source-panel__tools">
          <button type="button" className="icon-button" disabled={position <= 0} aria-label="Previous source"
            onClick={() => { const previous = sources[position - 1]; if (previous) onSelect(previous); }}><Icon name="left" /></button>
          <button type="button" className="icon-button" disabled={position < 0 || position >= sources.length - 1} aria-label="Next source"
            onClick={() => { const next = sources[position + 1]; if (next) onSelect(next); }}><Icon name="right" /></button>
          <button type="button" className="icon-button" onClick={onClose} aria-label="Close source"><Icon name="close" /></button>
        </div>
      </header>
      <blockquote className="source-panel__quote">{source.text}</blockquote>
      {exists ? (
        <>
          <div className="source-panel__bar">
            <span>Original page</span>
            <Link className="link-button" to={`/documents/${source.document_id}?page=${source.page}`}
              state={{ highlight: { page: source.page, rects: source.rects } }}>
              Open full document <Icon name="external" size={14} />
            </Link>
          </div>
          <div className="source-panel__pdf">
            <PdfView key={source.document_id} url={api.fileUrl(source.document_id)} zoom={1} highlight={highlight}
              initialPage={source.page} label={`${source.document_title}, page ${source.page}`} />
          </div>
        </>
      ) : (
        <p className="source-panel__missing">This document has been removed from the library, so the original page can no longer be shown.</p>
      )}
    </aside>
  );
}
