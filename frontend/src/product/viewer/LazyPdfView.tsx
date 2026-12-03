import { forwardRef, lazy, Suspense, type ComponentProps } from "react";
import type { PdfView as PdfViewComponent, PdfViewHandle } from "./PdfView";

// PDF.js is large: it loads the first time a page is shown, not with the app.
const Loaded = lazy(() => import("./PdfView").then((module) => ({ default: module.PdfView })));

/** The PDF view, loaded on first use. */
export const PdfView = forwardRef<PdfViewHandle, ComponentProps<typeof PdfViewComponent>>(function LazyPdfView(props, ref) {
  return (
    <Suspense fallback={<div className="pdf-view"><div className="pdf-view__state" role="status"><span className="spinner" aria-hidden="true" /> Opening PDF…</div></div>}>
      <Loaded {...props} ref={ref} />
    </Suspense>
  );
});
