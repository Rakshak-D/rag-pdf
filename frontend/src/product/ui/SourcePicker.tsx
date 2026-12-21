import { Link } from "react-router-dom";
import type { LibraryDocument } from "../api/types";
import { documentState } from "../format";
import { Cover } from "./Cover";
import { Icon } from "./Icon";

/** Pick documents by their covers. Only ready documents can be chosen; others show why not. */
export function SourcePicker({ documents, chosen, onChange, max = 10, label, compact = false }: {
  documents: LibraryDocument[]; chosen: string[]; onChange: (ids: string[]) => void; max?: number; label: string; compact?: boolean;
}) {
  if (!documents.length) {
    return <p className="source-picker__empty">Your library is empty. <Link to="/library">Add a PDF</Link> first.</p>;
  }
  return (
    <ul className={compact ? "source-picker source-picker--compact" : "source-picker"} aria-label={label}>
      {documents.map((doc) => {
        const state = documentState(doc);
        const ready = state.tone === "ready";
        const checked = chosen.includes(doc.id);
        const disabled = !checked && (!ready || chosen.length >= max);
        return (
          <li key={doc.id}>
            <label className={`source-pick${checked ? " source-pick--on" : ""}${disabled ? " source-pick--off" : ""}`}>
              <input type="checkbox" checked={checked} disabled={disabled}
                onChange={() => onChange(checked ? chosen.filter((id) => id !== doc.id) : [...chosen, doc.id])} />
              <span className="source-pick__cover"><Cover document={doc} size="small" />{checked ? <span className="source-pick__tick"><Icon name="check" size={12} /></span> : null}</span>
              <span className="source-pick__body">
                <span className="source-pick__title">{doc.title}</span>
                <span className="source-pick__meta">{ready ? `${doc.page_count ?? "?"} pages` : state.label}</span>
              </span>
            </label>
          </li>
        );
      })}
    </ul>
  );
}
