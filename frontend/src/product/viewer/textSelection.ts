/** Keeps a mouse selection in a PDF.js text layer where the pointer is.
 *
 * The text layer is absolutely positioned spans with empty space between them (paragraph gaps,
 * column gutters, line ends, images). Dragging over that space puts the pointer on the layer
 * itself, and the browser then extends the selection to some far point in DOM order: often most
 * of the page. PDF.js's own viewer (TextLayerBuilder in pdfjs-dist/web/pdf_viewer.mjs) prevents
 * this with an unselectable "endOfContent" element that covers the layer while a selection is
 * being made, and on older Chromium also moves that element next to the selection's moving end.
 * `RAG-PDF` uses the low-level TextLayer, so this is the same behaviour, ported.
 */

const layers = new Map<HTMLElement, HTMLElement>();
let listeners: AbortController | null = null;
let pointerDown = false;
let modernEngine: boolean | undefined;
let previousRange: Range | null = null;

function reset(end: HTMLElement, layer: HTMLElement): void {
  layer.append(end);
  end.style.width = "";
  end.style.height = "";
  end.style.userSelect = "";
  layer.classList.remove("selecting");
}

/** Chromium 148+ and Firefox keep the selection in place once the cover is under the pointer. */
function isModernEngine(sample: HTMLElement): boolean {
  if (getComputedStyle(sample).getPropertyValue("-moz-user-select") === "none") return true;
  const brands = (navigator as Navigator & { userAgentData?: { brands: Array<{ brand: string; version: string }> } }).userAgentData?.brands;
  const version = brands?.find((item) => item.brand === "Chromium")?.version ?? /\bChrome\/(\d+)\b/.exec(navigator.userAgent)?.[1];
  return Boolean(version) && Number.parseInt(version ?? "0", 10) >= 148;
}

function onSelectionChange(): void {
  const selection = document.getSelection();
  if (!selection || selection.rangeCount === 0) {
    layers.forEach(reset);
    return;
  }
  const active = new Set<HTMLElement>();
  for (let index = 0; index < selection.rangeCount; index += 1) {
    const range = selection.getRangeAt(index);
    if (range.collapsed && !pointerDown) continue;
    for (const layer of layers.keys()) if (!active.has(layer) && range.intersectsNode(layer)) active.add(layer);
  }
  for (const [layer, end] of layers) {
    if (active.has(layer)) layer.classList.add("selecting");
    else reset(end, layer);
  }
  const first = layers.keys().next().value;
  if (modernEngine === undefined && first) modernEngine = isModernEngine(first);
  if (modernEngine) return;

  // Older engines: put the cover right after (or before) the selection's moving end, so space the
  // pointer crosses belongs to that point in the text rather than to the end of the layer.
  const range = selection.getRangeAt(0);
  const modifyStart = previousRange !== null && (range.compareBoundaryPoints(Range.END_TO_END, previousRange) === 0
    || range.compareBoundaryPoints(Range.START_TO_END, previousRange) === 0);
  let anchor: Node | null = modifyStart ? range.startContainer : range.endContainer;
  if (anchor?.nodeType === Node.TEXT_NODE) anchor = anchor.parentNode;
  if (!modifyStart && range.endOffset === 0 && anchor) {
    do {
      while (anchor && !anchor.previousSibling) anchor = anchor.parentNode;
      anchor = anchor?.previousSibling ?? null;
    } while (anchor && !anchor.childNodes.length);
  }
  const element = anchor instanceof HTMLElement ? anchor : null;
  const layer = element?.parentElement?.closest<HTMLElement>(".textLayer");
  const end = layer ? layers.get(layer) : undefined;
  if (element && layer && end) {
    end.style.width = layer.style.width;
    end.style.height = layer.style.height;
    end.style.userSelect = "text";
    element.parentElement?.insertBefore(end, modifyStart ? element : element.nextSibling);
  }
  previousRange = range.cloneRange();
}

function listen(): void {
  if (listeners) return;
  listeners = new AbortController();
  const { signal } = listeners;
  document.addEventListener("pointerdown", () => { pointerDown = true; }, { signal });
  document.addEventListener("pointerup", () => { pointerDown = false; layers.forEach(reset); }, { signal });
  window.addEventListener("blur", () => { pointerDown = false; layers.forEach(reset); }, { signal });
  document.addEventListener("keyup", () => { if (!pointerDown) layers.forEach(reset); }, { signal });
  document.addEventListener("selectionchange", onSelectionChange, { signal });
}

/** The text position nearest a point, among a layer's spans. Vertical distance counts six times
 *  horizontal distance: just past a line's end means that line's end (not the line above, a gap
 *  away), and a nearby line in the same column beats a level line in the next column. */
export function nearestTextPoint(layer: HTMLElement, x: number, y: number): { node: Text; offset: number } | null {
  const rotation = Number(layer.dataset.mainRotation);
  const vertical = rotation === 90 || rotation === 270;
  const reverse = rotation === 180 || rotation === 270;
  let best: { span: HTMLElement; box: DOMRect; score: number } | null = null;
  for (const span of layer.querySelectorAll<HTMLElement>(":scope span:not(.markedContent)")) {
    const node = span.firstChild;
    if (!(node instanceof Text) || !node.data.trim()) continue;
    const box = span.getBoundingClientRect();
    if (!box.width || !box.height) continue;
    const dy = y < box.top ? box.top - y : y > box.bottom ? y - box.bottom : 0;
    const dx = x < box.left ? box.left - x : x > box.right ? x - box.right : 0;
    const score = vertical ? dy + dx * 6 : dx + dy * 6;
    if (!best || score < best.score) best = { span, box, score };
  }
  if (!best) return null;
  const node = best.span.firstChild as Text;
  const along = vertical ? (y - best.box.top) / best.box.height : (x - best.box.left) / best.box.width;
  const fraction = reverse ? 1 - along : along;
  if (fraction >= 1) return { node, offset: node.length };
  if (fraction <= 0) return { node, offset: 0 };
  const probeX = vertical ? best.box.left + best.box.width / 2 : x;
  const probeY = vertical ? y : best.box.top + best.box.height / 2;
  const doc = document as Document & { caretPositionFromPoint?: (px: number, py: number) => { offsetNode: Node; offset: number } | null };
  const position = doc.caretPositionFromPoint?.(probeX, probeY);
  if (position && position.offsetNode === node) return { node, offset: position.offset };
  const range = document.caretRangeFromPoint?.(probeX, probeY);
  if (range && range.startContainer === node) return { node, offset: range.startOffset };
  // Proportional fallback when hit-testing is unavailable.
  return { node, offset: Math.round(fraction * node.length) };
}

/** Add the selection cover to a rendered text layer. Returns the function that removes it. */
export function bindTextSelection(layer: HTMLElement): () => void {
  const end = document.createElement("div");
  end.className = "endOfContent";
  layer.append(end);
  const onDown = () => layer.classList.add("selecting");
  // Over empty space the browser would leave the selection where the pointer last crossed text;
  // move its focus to the nearest text instead, as ordinary web text behaves.
  let frame = 0;
  const isGap = (event: PointerEvent) => event.target === end || event.target === layer;
  const extendTo = (x: number, y: number) => {
    const selection = document.getSelection();
    if (!selection?.anchorNode || !layer.contains(selection.anchorNode)) return;
    const point = nearestTextPoint(layer, x, y);
    if (point && (selection.focusNode !== point.node || selection.focusOffset !== point.offset)) selection.extend(point.node, point.offset);
  };
  const onMove = (event: PointerEvent) => {
    cancelAnimationFrame(frame);
    if (!(event.buttons & 1) || !isGap(event) || !layer.classList.contains("selecting")) return;
    const { clientX, clientY } = event;
    frame = requestAnimationFrame(() => {
      if (pointerDown && layer.classList.contains("selecting")) extendTo(clientX, clientY);
    });
  };
  const onUp = (event: PointerEvent) => {
    cancelAnimationFrame(frame);
    // PdfView snapshots the range on mouseup. Commit the gap endpoint even if the
    // drag's final animation frame has not run, before the document resets the cover.
    if (event.button === 0 && pointerDown && isGap(event) && layer.classList.contains("selecting")) {
      extendTo(event.clientX, event.clientY);
    }
  };
  layer.addEventListener("mousedown", onDown);
  layer.addEventListener("pointermove", onMove);
  layer.addEventListener("pointerup", onUp);
  layers.set(layer, end);
  listen();
  return () => {
    cancelAnimationFrame(frame);
    layer.removeEventListener("pointermove", onMove);
    layer.removeEventListener("pointerup", onUp);
    layer.removeEventListener("mousedown", onDown);
    layer.classList.remove("selecting");
    end.remove();
    layers.delete(layer);
    if (!layers.size) {
      listeners?.abort();
      listeners = null;
      previousRange = null;
    }
  };
}
