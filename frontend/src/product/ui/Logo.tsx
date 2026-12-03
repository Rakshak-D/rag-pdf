/** The RAG-PDF mark: a page with its corner folded, and one line run over with a highlighter that
 *  slips past the page's edge, the moment a passage becomes evidence.
 *
 * Motion carries meaning: the stroke is drawn once when the app opens; while something is being
 * read or written (an answer, a document being prepared) a highlighter sweeps across the line; on
 * hover the corner lifts. The sweep is an HTML layer animated with transforms only, so it runs on
 * the compositor and costs the main thread (and the model beside it) nothing. Reduced motion keeps
 * it still.
 */
export function Mark({ size = 24, busy = false, className = "" }: { size?: number; busy?: boolean; className?: string }) {
  return (
    <span className={`mark${busy ? " mark--busy" : ""}${className ? ` ${className}` : ""}`} style={{ width: size, height: size }} aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 32 32" focusable="false">
        <path className="mark__sheet" d="M8.2 3.6H19.4L25.4 9.6V26.8A1.6 1.6 0 0 1 23.8 28.4H8.2A1.6 1.6 0 0 1 6.6 26.8V5.2A1.6 1.6 0 0 1 8.2 3.6Z" />
        <path className="mark__fold" d="M19.4 3.6V8A1.6 1.6 0 0 0 21 9.6H25.4" />
        <path className="mark__stroke" d="M9.2 17.2H28.6" />
        <path className="mark__line mark__line--1" d="M10.4 12.4H18.6" />
        <path className="mark__line mark__line--2" d="M10.4 17.2H21.4" />
        <path className="mark__line mark__line--3" d="M10.4 22H16.8" />
      </svg>
      {busy ? <span className="mark__sweep"><i /></span> : null}
    </span>
  );
}

export function Brand({ busy = false, compact = false }: { busy?: boolean; compact?: boolean }) {
  return (
    <span className={compact ? "brand brand--compact" : "brand"} aria-label="RAG-PDF">
      <Mark size={26} busy={busy} />
      {compact ? null : <span className="brand__name" aria-hidden="true">RAG<span>-</span>PDF</span>}
    </span>
  );
}
