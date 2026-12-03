import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type RefObject } from "react";
import { Icon } from "../ui/Icon";
import {
  boundsOf, boxBetween, clampPoint, dragHandle, HANDLES, MIN_REGION_PX, moveShape, nudge, scaleShape, simplifyShape,
  type Box, type Handle, type Point,
} from "./regions";

/** How a drag on the page selects: a rectangle, or an outline drawn by hand. */
export type DrawMode = "box" | "free";

/** A selected area in page pixels. `points` is present for an irregular outline. */
export interface Selected extends Box { points?: Point[] | undefined }

interface RegionLayerProps {
  page: number;
  /** The page element, for turning pointer positions into page pixels. */
  host: RefObject<HTMLElement | null>;
  size: { width: number; height: number };
  /** Drawing mode: the next drag on the page selects an area. */
  drawing: DrawMode | false;
  /** Detected pictures, in page pixels. */
  found: Array<Selected & { caption: string }>;
  hovered: number;
  selected: Selected | null;
  /** The selection is being adjusted: only then can it be moved or reshaped. A picked picture holds still. */
  editing: boolean;
  /** Ctrl or Cmd + press on the area being adjusted: collect it rather than move it. */
  onCollect: () => void;
  onEdit: () => void;
  onDraw: (area: Selected) => void;
  onPick: (index: number) => void;
  /** The selected area was moved, resized or reshaped. */
  onAdjust: (area: Selected) => void;
  onDismiss: () => void;
  /** True while the pointer is changing the area, so nothing floats over what is being adjusted. */
  onBusy: (busy: boolean) => void;
}

/** A press only becomes a drag after this many pixels, so a click never nudges the box. */
const DRAG_START = 3;

/** The detected picture that is already selected needs no "select" affordance of its own. */
const sameBox = (a: Box, b: Box) => Math.abs(a.left - b.left) < 14 && Math.abs(a.top - b.top) < 14
  && Math.abs(a.width - b.width) < 24 && Math.abs(a.height - b.height) < 24;

function pagePoint(host: HTMLElement, event: { clientX: number; clientY: number }): Point {
  const bounds = host.getBoundingClientRect();
  return { x: event.clientX - bounds.left, y: event.clientY - bounds.top };
}

interface At { clientX: number; clientY: number }

/** Follow a pointer from where it went down until it is released (or the drag is cancelled with
 *  Escape). With a `scroller`, holding the pointer near its edge scrolls it, so an area can be
 *  larger than what is visible, but never past the edge of `within` (the page being selected on);
 *  `move` is called again whenever the page moves under the pointer. */
export function track(move: (event: At) => void, end: (event: PointerEvent | null) => void, scroller?: Element | null,
  within?: Element | null) {
  let last: At | null = null;
  let frame = 0;
  const onMove = (event: PointerEvent) => { last = { clientX: event.clientX, clientY: event.clientY }; move(last); };
  const onScroll = () => { if (last) move(last); };
  const edge = () => {
    frame = window.requestAnimationFrame(edge);
    if (!last || !scroller) return;
    const bounds = scroller.getBoundingClientRect();
    const page = within?.getBoundingClientRect();
    // How far the page still continues beyond each edge of the view (with a little margin).
    const room = (beyond: number) => (page ? Math.max(0, beyond + 16) : Infinity);
    const speed = (near: number) => Math.min(12, Math.max(0, (36 - near) / 3));
    const dy = Math.min(speed(bounds.bottom - last.clientY), room((page?.bottom ?? 0) - bounds.bottom))
      - Math.min(speed(last.clientY - bounds.top), room(bounds.top - (page?.top ?? 0)));
    const dx = Math.min(speed(bounds.right - last.clientX), room((page?.right ?? 0) - bounds.right))
      - Math.min(speed(last.clientX - bounds.left), room(bounds.left - (page?.left ?? 0)));
    if (dy || dx) scroller.scrollBy(dx, dy);
  };
  const stop = (event: PointerEvent | null) => {
    window.cancelAnimationFrame(frame);
    scroller?.removeEventListener("scroll", onScroll);
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("pointercancel", cancel);
    window.removeEventListener("keydown", key, true);
    end(event);
  };
  const up = (event: PointerEvent) => stop(event);
  const cancel = () => stop(null);
  const key = (event: KeyboardEvent) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); stop(null); } };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", cancel);
  window.addEventListener("keydown", key, true);
  if (scroller) {
    scroller.addEventListener("scroll", onScroll);
    if (typeof window.requestAnimationFrame === "function") frame = window.requestAnimationFrame(edge);
  }
}

const path = (points: Point[]) => points.map((point) => `${point.x},${point.y}`).join(" ");
const relative = (points: Point[], box: Box) => points.map((point) => ({ x: point.x - box.left, y: point.y - box.top }));
const area = (points: Point[]): Selected => ({ ...boundsOf(points), points });

export function RegionLayer({ page, host, size, drawing, found, hovered, selected, editing, onCollect, onEdit, onDraw, onPick, onAdjust, onDismiss, onBusy }: RegionLayerProps) {
  const [draft, setDraft] = useState<Selected | null>(null);
  const [live, setLive] = useState<Selected | null>(null);
  const frame = useRef<HTMLDivElement>(null);
  const settledKey = selected ? `${selected.left},${selected.top},${selected.width},${selected.height},${selected.points ? path(selected.points) : ""}` : "";
  useEffect(() => { setLive(null); }, [settledKey]);
  // A new selection takes focus, so the arrow keys and Escape work at once.
  const had = useRef(false);
  useEffect(() => {
    if (selected && !had.current) frame.current?.focus({ preventScroll: true });
    had.current = Boolean(selected);
  }, [selected]);

  const startDraw = (event: ReactPointerEvent) => {
    const element = host.current;
    if (!element || event.button !== 0) return;
    event.preventDefault();
    const from = pagePoint(element, event);
    const trail: Point[] = [clampPoint(from, size)];
    let result: Selected = boxBetween(from, from, size);
    track((next) => {
      const at = pagePoint(element, next);
      if (drawing === "free") {
        const point = clampPoint(at, size);
        const previous = trail[trail.length - 1] as Point;
        if (Math.hypot(point.x - previous.x, point.y - previous.y) >= 3 && trail.length < 2000) trail.push(point);
        result = area(trail.slice());
      } else {
        result = boxBetween(from, at, size);
      }
      setDraft(result);
    }, (released) => {
      setDraft(null);
      if (!released || result.width < MIN_REGION_PX || result.height < MIN_REGION_PX) return;
      if (drawing === "free") {
        const outline = simplifyShape(trail);
        if (outline.length >= 3) onDraw(area(outline));
      } else onDraw(result);
    }, element.closest(".pdf-view"), element);
  };

  /** Drag the selection: `change` turns the pointer's movement into the new area. */
  const startDrag = (event: ReactPointerEvent, change: (origin: Selected, from: Point, to: Point) => Selected) => {
    const element = host.current;
    const origin = live ?? selected;
    if (!element || !origin || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.ctrlKey || event.metaKey) { onCollect(); return; }
    frame.current?.focus({ preventScroll: true });
    const from = pagePoint(element, event);
    const start = { x: event.clientX, y: event.clientY };
    let result = origin;
    let moved = false;
    track((next) => {
      if (!moved && Math.hypot(next.clientX - start.x, next.clientY - start.y) < DRAG_START) return;
      if (!moved) onBusy(true);
      moved = true;
      result = change(origin, from, pagePoint(element, next));
      setLive(result);
    }, (released) => {
      if (moved) onBusy(false);
      if (released && moved) onAdjust(result);
      else setLive(null);
    }, element.closest(".pdf-view"), element);
  };

  const startMove = (event: ReactPointerEvent) => startDrag(event, (origin, from, to) => origin.points
    ? area(moveShape(origin.points, to.x - from.x, to.y - from.y, size))
    : nudge(origin, to.x - from.x, to.y - from.y, false, size));
  const startResize = (event: ReactPointerEvent, handle: Handle) => startDrag(event, (origin, _from, to) => dragHandle(origin, handle, to, size));
  /** Drag one corner of an outline; dragging a point in the middle of an edge adds a corner there. */
  const startVertex = (event: ReactPointerEvent, index: number, insert: boolean) => startDrag(event, (origin, _from, to) => {
    const points = (origin.points ?? []).slice();
    points.splice(index, insert ? 0 : 1, clampPoint(to, size));
    return area(points);
  });

  const removeVertex = (index: number) => {
    const points = (selected?.points ?? []).filter((_point, at) => at !== index);
    if (points.length >= 3) onAdjust(area(points));
  };

  const onKeyDown = (event: ReactKeyboardEvent) => {
    const origin = selected;
    if (!origin) return;
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onDismiss(); return; }
    if (!editing) {
      // A picked picture does not move: Enter or E starts adjusting it.
      if (event.key === "Enter" || event.key.toLowerCase() === "e") { event.preventDefault(); onEdit(); }
      return;
    }
    const step = event.altKey ? 1 : 8;
    const delta: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    const change = delta[event.key];
    if (!change) return;
    event.preventDefault();
    if (origin.points) {
      onAdjust(area(event.shiftKey ? scaleShape(origin.points, change[0], change[1], size) : moveShape(origin.points, change[0], change[1], size)));
    } else onAdjust(nudge(origin, change[0], change[1], event.shiftKey, size));
  };

  const shown = editing ? live ?? selected : selected;
  const outline = shown?.points ? relative(shown.points, shown) : null;
  // Mid-edge points are offered only where the edge is long enough to grab one without hitting a corner.
  const middles = outline ? outline.map((point, index) => {
    const next = outline[(index + 1) % outline.length] as Point;
    return { x: (point.x + next.x) / 2, y: (point.y + next.y) / 2, at: index + 1, long: Math.hypot(next.x - point.x, next.y - point.y) > 44 };
  }).filter((middle) => middle.long) : [];

  return (
    <div className="region-layer">
      {drawing ? <div className="region-draw" data-region-draw={page} onPointerDown={startDraw} /> : null}
      {!drawing ? found.map((box, index) => (shown && sameBox(box, shown) ? null : (
        <div key={index} className={`region-found${index === hovered ? " region-found--on" : ""}${box.points ? " region-found--shaped" : ""}`}
          style={{ left: box.left, top: box.top, width: box.width, height: box.height }}>
          {box.points ? (
            <svg className="region-outline" width={box.width} height={box.height} aria-hidden="true"><polygon points={path(relative(box.points, box))} /></svg>
          ) : null}
          {/* Always present, so every detected picture can be reached with Tab. */}
          <button type="button" className="region-found__pick" onClick={() => onPick(index)}
            aria-label={`Select ${box.caption ? `figure: ${box.caption.slice(0, 80)}` : `picture ${index + 1} on page ${page}`}`}>
            <Icon name="crop" size={13} /><span aria-hidden="true">Select figure</span>
          </button>
        </div>
      ))) : null}
      {draft ? (draft.points ? (
        <svg className="region-trail" width={size.width} height={size.height} aria-hidden="true"><polygon points={path(draft.points)} /></svg>
      ) : <div className="region-box region-box--draft" style={draft} aria-hidden="true" />) : null}
      {shown ? (
        <div ref={frame} className={`region-box${outline ? " region-box--shaped" : ""}${editing ? " region-box--editing" : " region-box--picked"}`}
          style={{ left: shown.left, top: shown.top, width: shown.width, height: shown.height }}
          tabIndex={0} role="group" data-region-selected={page}
          aria-label={editing ? `Adjusting the ${outline ? "outline" : "area"} on page ${page}. Arrow keys move it, Shift and arrow keys resize it, Escape closes it.`
            : `Selected ${outline ? "picture" : "area"} on page ${page}. Press E to adjust it, Escape to close it.`}
          onPointerDown={editing && !outline ? startMove : undefined} onKeyDown={onKeyDown}>
          {outline ? (
            <>
              <svg className="region-outline" width={shown.width} height={shown.height}>
                <polygon points={path(outline)} onPointerDown={editing ? startMove : undefined} />
              </svg>
              {editing ? middles.map((middle) => (
                <span key={`mid-${middle.at}`} className="region-box__point region-box__point--middle" style={{ left: middle.x, top: middle.y }}
                  aria-hidden="true" onPointerDown={(event) => startVertex(event, middle.at, true)} />
              )) : null}
              {editing ? outline.map((point, index) => (
                <span key={index} className="region-box__point" style={{ left: point.x, top: point.y }} aria-hidden="true"
                  onPointerDown={(event) => startVertex(event, index, false)} onDoubleClick={() => removeVertex(index)} />
              )) : null}
            </>
          ) : editing ? HANDLES.map((handle) => (
            <span key={handle} className={`region-box__handle region-box__handle--${handle}`} aria-hidden="true"
              onPointerDown={(event) => startResize(event, handle)} />
          )) : null}
        </div>
      ) : null}
    </div>
  );
}
