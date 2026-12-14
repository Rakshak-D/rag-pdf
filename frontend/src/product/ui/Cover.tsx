import { EngineImage } from "../EngineImage";
import { useState } from "react";
import { api } from "../api/client";
import type { LibraryDocument } from "../api/types";
import { documentState } from "../format";

/** The first page of a document, or a quiet typographic stand-in until it exists. */
export function Cover({ document, size = "medium" }: { document: LibraryDocument; size?: "tiny" | "small" | "medium" | "large" | "shelf" }) {
  const [failed, setFailed] = useState(false);
  const state = documentState(document);
  const working = state.tone === "working" || state.tone === "waiting";
  const showImage = document.has_cover && !failed;
  return (
    <span className={`cover cover--${size}${working ? " cover--working" : ""}`} aria-hidden="true">
      {showImage ? (
        <EngineImage src={`${api.coverUrl(document.id)}?v=${document.indexed_at ?? document.updated_at}`} alt="" loading="lazy" decoding="async"
          onError={() => setFailed(true)} />
      ) : (
        <span className="cover__blank">
          <span className="cover__initial">{document.title.trim().charAt(0).toUpperCase() || "P"}</span>
          <span className="cover__lines"><i /><i /><i /><i /></span>
        </span>
      )}
      {working ? (
        <span className="cover__progress">
          <span className="cover__bar" style={{ transform: `scaleX(${Math.max(0.04, state.progress ?? 0)})` }} />
        </span>
      ) : null}
    </span>
  );
}
