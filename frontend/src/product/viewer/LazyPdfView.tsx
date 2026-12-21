import { forwardRef, lazy, Suspense, type ComponentProps } from "react";
import type { PdfView as PdfViewComponent, PdfViewHandle } from "./PdfView";

// PDF.js is large: it loads the first time a page is shown, not with the app.
const Loaded = lazy<typeof PdfViewComponent>(async () => {
  try {
    return { default: (await import("./PdfView")).PdfView };
  } catch {
    // A tab may outlive a deploy. Keep the workspace mounted until the reader chooses to reload.
    const Unavailable = forwardRef<PdfViewHandle, ComponentProps<typeof PdfViewComponent>>(function Unavailable() {
      return <div className="pdf-view">
        <div className="pdf-view__state pdf-view__state--error" role="alert">
          The reader could not load. Save any edits, then reload.
          <button className="button" onClick={() => window.location.reload()}>Reload page</button>
        </div>
      </div>;
    });
    return { default: Unavailable };
  }
});

/** The PDF view, loaded on first use. */
export const PdfView = forwardRef<PdfViewHandle, ComponentProps<typeof PdfViewComponent>>(function LazyPdfView(props, ref) {
  return (
    <Suspense fallback={<div className="pdf-view"><div className="pdf-view__state" role="status"><span className="spinner" aria-hidden="true" /> Opening PDF…</div></div>}>
      <Loaded {...props} ref={ref} />
    </Suspense>
  );
});
