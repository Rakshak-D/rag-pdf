/** Geometry for visual regions. Regions are kept in PDF user space (origin bottom-left, unrotated),
 *  so they stay put through zoom, rotation, scrolling and high-DPI screens; pixels are only used to
 *  draw them and to read the pointer. */

export interface Box { left: number; top: number; width: number; height: number }
export interface Point { x: number; y: number }
interface Size { width: number; height: number }

/** A selected area of one page. */
export interface RegionSelection {
  page: number;
  /** [x0, y0, x1, y1] in PDF user space; for an outline, its bounding box. */
  rect: number[];
  /** A freeform or irregular outline, as PDF user space points. */
  shape?: number[][];
}

/** A picture found on a page by the server. */
export interface PageRegion {
  kind: "image" | "drawing";
  rect: number[];
  caption: string;
  /** The PDF draws this picture through a non-rectangular clipping path: its exact visible outline. */
  shape?: number[][];
}

interface Converter {
  convertToPdfPoint: (x: number, y: number) => number[];
}

export const MIN_REGION_PX = 8;
/** An outline drawn by hand is simplified to at most this many corners, so each stays draggable. */
export const MAX_DRAWN_POINTS = 24;

const round = (value: number) => Math.round(value * 100) / 100;
const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), high);

export function pdfRectFromBox(viewport: Converter, box: Box): number[] {
  const [ax = 0, ay = 0] = viewport.convertToPdfPoint(box.left, box.top);
  const [bx = 0, by = 0] = viewport.convertToPdfPoint(box.left + box.width, box.top + box.height);
  return [Math.min(ax, bx), Math.min(ay, by), Math.max(ax, bx), Math.max(ay, by)].map(round);
}

export function pdfShapeFromPoints(viewport: Converter, points: Point[]): number[][] {
  return points.map((point) => viewport.convertToPdfPoint(point.x, point.y).slice(0, 2).map(round));
}

export function boundsOfPdf(shape: number[][]): number[] {
  const xs = shape.map((point) => point[0] ?? 0);
  const ys = shape.map((point) => point[1] ?? 0);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

export function boundsOf(points: Point[]): Box {
  const xs = points.map((point) => point.x);
  const ys = points.map((point) => point.y);
  const left = Math.min(...xs);
  const top = Math.min(...ys);
  return { left, top, width: Math.max(...xs) - left, height: Math.max(...ys) - top };
}

export function clampPoint(point: Point, size: Size): Point {
  return { x: clamp(point.x, 0, size.width), y: clamp(point.y, 0, size.height) };
}

/** The box spanned by two points, kept inside a page of `size`. */
export function boxBetween(a: Point, b: Point, size: Size): Box {
  const first = clampPoint(a, size);
  const second = clampPoint(b, size);
  return { left: Math.min(first.x, second.x), top: Math.min(first.y, second.y),
    width: Math.abs(second.x - first.x), height: Math.abs(second.y - first.y) };
}

/** Move (or, with `resize`, grow or shrink from the bottom-right) within the page. */
export function nudge(box: Box, dx: number, dy: number, resize: boolean, size: Size): Box {
  if (resize) {
    return { ...box, width: clamp(box.width + dx, MIN_REGION_PX, size.width - box.left),
      height: clamp(box.height + dy, MIN_REGION_PX, size.height - box.top) };
  }
  return { ...box, left: clamp(box.left + dx, 0, size.width - box.width), top: clamp(box.top + dy, 0, size.height - box.height) };
}

export type Handle = "nw" | "n" | "ne" | "e" | "se" | "s" | "sw" | "w";
export const HANDLES: Handle[] = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];

/** Drag one edge or corner to a point. Only the dragged edges move; they stop short of the opposite
 *  edge instead of crossing it, so a box never jumps or turns inside out under the pointer. */
export function dragHandle(box: Box, handle: Handle, point: Point, size: Size): Box {
  const at = clampPoint(point, size);
  let { left, top } = box;
  let right = box.left + box.width;
  let bottom = box.top + box.height;
  if (handle.includes("w")) left = Math.min(at.x, right - MIN_REGION_PX);
  if (handle.includes("e")) right = Math.max(at.x, left + MIN_REGION_PX);
  if (handle.includes("n")) top = Math.min(at.y, bottom - MIN_REGION_PX);
  if (handle.includes("s")) bottom = Math.max(at.y, top + MIN_REGION_PX);
  return { left, top, width: right - left, height: bottom - top };
}

/** Move a whole outline, stopping at the page edges without distorting it. */
export function moveShape(points: Point[], dx: number, dy: number, size: Size): Point[] {
  const box = boundsOf(points);
  const x = clamp(dx, -box.left, size.width - box.left - box.width);
  const y = clamp(dy, -box.top, size.height - box.top - box.height);
  return points.map((point) => ({ x: point.x + x, y: point.y + y }));
}

/** Stretch an outline from the top-left of its bounds (Shift + arrow keys). */
export function scaleShape(points: Point[], dx: number, dy: number, size: Size): Point[] {
  const box = boundsOf(points);
  const target = nudge(box, dx, dy, true, size);
  const sx = box.width ? target.width / box.width : 1;
  const sy = box.height ? target.height / box.height : 1;
  return points.map((point) => ({ x: box.left + (point.x - box.left) * sx, y: box.top + (point.y - box.top) * sy }));
}

export function polygonArea(points: Point[]): number {
  let total = 0;
  points.forEach((a, index) => {
    const b = points[(index + 1) % points.length] as Point;
    total += a.x * b.y - b.x * a.y;
  });
  return Math.abs(total) / 2;
}

/** Remove the corners that change a closed outline least, until it is small and nearly the same shape. */
export function simplifyShape(points: Point[], limit = MAX_DRAWN_POINTS, tolerance = 40): Point[] {
  const kept = points.slice();
  const cost = (index: number) => polygonArea([kept[(index - 1 + kept.length) % kept.length] as Point, kept[index] as Point,
    kept[(index + 1) % kept.length] as Point]);
  while (kept.length > 3) {
    let least = 0;
    let amount = Infinity;
    for (let index = 0; index < kept.length; index += 1) {
      const value = cost(index);
      if (value < amount) { amount = value; least = index; }
    }
    if (kept.length <= limit && amount > tolerance) break;
    kept.splice(least, 1);
  }
  return kept;
}

/** Even-odd test: whether a point is inside an outline. */
export function insideShape(points: Point[], x: number, y: number): boolean {
  let inside = false;
  points.forEach((a, index) => {
    const b = points[(index + 1) % points.length] as Point;
    if ((a.y > y) !== (b.y > y) && x < a.x + ((y - a.y) / (b.y - a.y)) * (b.x - a.x)) inside = !inside;
  });
  return inside;
}

/** The smallest picture containing a point (so a figure inside a figure can be picked). An irregular
 *  picture is only hit inside its outline, so text wrapped around it stays out of reach of the click. */
export function smallestAt(boxes: Array<Box & { points?: Point[] | undefined }>, x: number, y: number): number {
  let best = -1;
  let area = Infinity;
  boxes.forEach((box, index) => {
    if (x < box.left || x > box.left + box.width || y < box.top || y > box.top + box.height) return;
    if (box.points && !insideShape(box.points, x, y)) return;
    const size = box.width * box.height;
    if (size < area) { best = index; area = size; }
  });
  return best;
}

/** Whether a point is inside a box, or inside its outline when it has one. */
export function within(area: Box & { points?: Point[] | undefined }, x: number, y: number): boolean {
  if (x < area.left || x > area.left + area.width || y < area.top || y > area.top + area.height) return false;
  return area.points ? insideShape(area.points, x, y) : true;
}

/** Whether two PDF rectangles are the same area (within a point). */
export function sameRect(a: number[], b: number[]): boolean {
  return a.length === b.length && a.every((value, index) => Math.abs(value - (b[index] ?? 0)) < 1);
}

/** Whether two selections are the same area of the same page, outline included. */
export function sameRegion(a: { page: number; rect: number[]; shape?: number[][] | undefined },
  b: { page: number; rect: number[]; shape?: number[][] | undefined }): boolean {
  const left = a.shape ?? [];
  const right = b.shape ?? [];
  return a.page === b.page && sameRect(a.rect, b.rect) && left.length === right.length
    && left.every((point, index) => sameRect(point, right[index] ?? []));
}
