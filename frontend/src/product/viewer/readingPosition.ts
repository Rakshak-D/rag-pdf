/** Where the reader is. One model for the page number, the highlighted outline entry, jumps and
 *  zoom, so they cannot disagree: everything is measured at a "reading line" a little below the top
 *  of the view. */

/** A place the reader can be taken to, such as an outline entry. */
export interface Anchor {
  key: string;
  page: number;
  /** In PDF space; without it the anchor is the top of its page. */
  rect?: number[] | undefined;
}

export interface PageBox {
  page: number;
  top: number;
  height: number;
}

/** How far below the top of the view the reading line sits. */
export function readingLine(viewHeight: number): number {
  return Math.min(140, viewHeight * 0.28);
}

/** The page under the reading line: the last page that starts at or above it. */
export function pageAt(pages: PageBox[], line: number): number {
  let current = pages[0]?.page ?? 1;
  for (const box of pages) {
    if (box.top > line) break;
    current = box.page;
  }
  return current;
}

/** The anchor being read: the last one, in document order, that has reached the reading line.
 *  `offsetOf` gives a position in scroll coordinates, or null when its page has not been laid out. */
export function anchorAt(anchors: Anchor[], line: number, currentPage: number, offsetOf: (anchor: Anchor) => number | null): string | null {
  let best: { key: string; page: number; offset: number } | null = null;
  for (const anchor of anchors) {
    if (anchor.page > currentPage) continue;
    // Anchors on earlier pages have certainly been passed; on this page only those above the line.
    const offset = offsetOf(anchor);
    if (anchor.page === currentPage && offset !== null && offset > line) continue;
    const position = offset ?? 0;
    if (!best || anchor.page > best.page || (anchor.page === best.page && position >= best.offset)) {
      best = { key: anchor.key, page: anchor.page, offset: position };
    }
  }
  return best?.key ?? null;
}
