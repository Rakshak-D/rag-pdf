import { EngineImage } from "../EngineImage";
import { api } from "../api/client";
import type { Source } from "../api/types";
import { useState } from "react";

/** Wider than this, a picture takes the whole row: a left-to-right diagram in a third of it is unreadable. */
const WIDE = 2.8;

function FigureCard({ source, onOpen, active }: { source: Source; onOpen: () => void; active: boolean }) {
  const [failed, setFailed] = useState(false);
  const [wide, setWide] = useState(false);
  const rect = source.rects[0];
  const captioned = !/^Figure on page \d+$/.test(source.text);
  // What the reader may take from the picture: looked at by a model, only retrieved, or similar-looking.
  const note = source.viewed ? "" : source.supporting ? (source.cited ? " · similar by its pixels" : " · related, not examined") : " · not examined";
  // A related picture has no citation number: the answer's text never referred to it.
  const numbered = !source.supporting || source.cited;
  return (
    <figure className={`answer-figure${active ? " answer-figure--active" : ""}${wide ? " answer-figure--wide" : ""}`}>
      <button type="button" className="answer-figure__open" onClick={onOpen}
        aria-label={`Open ${numbered ? `figure ${source.n}` : "related figure"}: ${source.document_title}, page ${source.page}`}>
        {rect && !failed ? <EngineImage src={api.cropUrl(source.document_id, source.page, rect, 720, source.shape)} alt={captioned ? source.text : ""}
          loading="lazy" onError={() => setFailed(true)}
          onLoad={(event) => { const image = event.currentTarget; setWide(image.naturalWidth > WIDE * image.naturalHeight); }} /> : <span className="answer-figure__missing">The picture can no longer be shown.</span>}
      </button>
      <figcaption>
        {numbered ? <span className="source-chip__n">{source.n}</span> : null}
        <span className="answer-figure__text">
          {captioned ? <span className="answer-figure__caption" title={source.text}>{source.text}</span> : null}
          <span className="answer-figure__where" title={`${source.document_title} · p. ${source.page}${note}`}>
            <span className="answer-figure__title">{source.document_title}</span> · p. {source.page}{note}</span>
        </span>
      </figcaption>
    </figure>
  );
}

/** Pictures from the documents, as part of an answer. Each opens on its page. */
export function AnswerFigures({ items, onOpen, active }: { items: Source[]; onOpen: (source: Source) => void; active: number | null }) {
  return (
    <div className={`answer-figures${items.length === 1 ? " answer-figures--one" : ""}`}>
      {items.map((source) => <FigureCard key={source.n} source={source} onOpen={() => onOpen(source)} active={active === source.n} />)}
    </div>
  );
}
