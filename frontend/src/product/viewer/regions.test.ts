import { describe, expect, it } from "vitest";
import {
  boundsOf, boundsOfPdf, boxBetween, dragHandle, insideShape, MAX_DRAWN_POINTS, MIN_REGION_PX, moveShape, nudge, pdfRectFromBox,
  pdfShapeFromPoints, polygonArea, sameRect, sameRegion, scaleShape, simplifyShape, smallestAt,
} from "./regions";

const page = { width: 600, height: 800 };
/** A page shown at 1.5×, like a PDF.js viewport: y runs upwards in PDF space. */
const upright = { convertToPdfPoint: (x: number, y: number) => [x / 1.5, (800 - y) / 1.5] };
/** The same page turned 90 degrees: screen x follows PDF y. */
const turned = { convertToPdfPoint: (x: number, y: number) => [y / 1.5, x / 1.5] };
const stepped = [{ x: 0, y: 0 }, { x: 60, y: 0 }, { x: 60, y: 40 }, { x: 100, y: 40 }, { x: 100, y: 100 }, { x: 0, y: 100 }];

describe("selected areas", () => {
  it("spans two points in either direction and stays on the page", () => {
    expect(boxBetween({ x: 200, y: 300 }, { x: 50, y: 100 }, page)).toEqual({ left: 50, top: 100, width: 150, height: 200 });
    expect(boxBetween({ x: -40, y: -10 }, { x: 900, y: 900 }, page)).toEqual({ left: 0, top: 0, width: 600, height: 800 });
  });

  it("stores PDF coordinates that do not depend on how the page is shown", () => {
    expect(pdfRectFromBox(upright, { left: 150, top: 200, width: 150, height: 100 })).toEqual([100, 333.33, 200, 400]);
    expect(pdfRectFromBox(turned, { left: 150, top: 300, width: 150, height: 150 })).toEqual([200, 100, 300, 200]);
    const shape = pdfShapeFromPoints(upright, [{ x: 150, y: 200 }, { x: 300, y: 200 }, { x: 150, y: 300 }]);
    expect(boundsOfPdf(shape)).toEqual([100, 333.33, 200, 400]);
  });

  it("moves and resizes without leaving the page or vanishing", () => {
    const box = { left: 500, top: 10, width: 80, height: 60 };
    expect(nudge(box, 100, -100, false, page)).toEqual({ left: 520, top: 0, width: 80, height: 60 });
    expect(nudge(box, 100, -100, true, page)).toEqual({ left: 500, top: 10, width: 100, height: MIN_REGION_PX });
  });

  it("moves only the edges being dragged, which never cross the opposite ones", () => {
    const box = { left: 100, top: 100, width: 100, height: 100 };
    expect(dragHandle(box, "se", { x: 260, y: 240 }, page)).toEqual({ left: 100, top: 100, width: 160, height: 140 });
    expect(dragHandle(box, "n", { x: 5, y: 40 }, page)).toEqual({ left: 100, top: 40, width: 100, height: 160 });
    expect(dragHandle(box, "e", { x: 900, y: 900 }, page)).toEqual({ left: 100, top: 100, width: 500, height: 100 });
    // Past the far edge: the box stops at its smallest size where it is, instead of jumping across.
    expect(dragHandle(box, "nw", { x: 400, y: 400 }, page)).toEqual({ left: 200 - MIN_REGION_PX, top: 200 - MIN_REGION_PX,
      width: MIN_REGION_PX, height: MIN_REGION_PX });
    expect(dragHandle(box, "e", { x: 0, y: 150 }, page)).toEqual({ left: 100, top: 100, width: MIN_REGION_PX, height: 100 });
  });

  it("moves and stretches an outline without distorting it at the page edge", () => {
    const moved = moveShape(stepped, -50, 20, page);
    expect(boundsOf(moved)).toEqual({ left: 0, top: 20, width: 100, height: 100 });
    expect(polygonArea(moved)).toBeCloseTo(polygonArea(stepped));
    expect(boundsOf(scaleShape(stepped, 100, 0, page))).toEqual({ left: 0, top: 0, width: 200, height: 100 });
  });

  it("keeps a traced outline's corners while dropping the noise along its edges", () => {
    const traced = stepped.flatMap((point, index) => {
      const next = stepped[(index + 1) % stepped.length] ?? point;
      return Array.from({ length: 20 }, (_item, step) => ({ x: point.x + ((next.x - point.x) * step) / 20, y: point.y + ((next.y - point.y) * step) / 20 }));
    });
    const simple = simplifyShape(traced);
    expect(simple.length).toBe(6);
    expect(polygonArea(simple)).toBeCloseTo(polygonArea(stepped), 0);
    const circle = Array.from({ length: 400 }, (_item, index) => ({ x: 300 + 200 * Math.cos(index / 63.66), y: 300 + 200 * Math.sin(index / 63.66) }));
    expect(simplifyShape(circle).length).toBeLessThanOrEqual(MAX_DRAWN_POINTS);
    expect(polygonArea(simplifyShape(circle)) / polygonArea(circle)).toBeGreaterThan(0.98);
  });

  it("picks the smallest picture under the pointer, and only inside an irregular outline", () => {
    const boxes = [{ left: 0, top: 0, width: 500, height: 500 }, { left: 100, top: 100, width: 50, height: 50 }];
    expect(smallestAt(boxes, 120, 120)).toBe(1);
    expect(smallestAt(boxes, 10, 10)).toBe(0);
    expect(smallestAt(boxes, 590, 590)).toBe(-1);
    const shaped = [{ ...boundsOf(stepped), points: stepped }];
    expect(smallestAt(shaped, 30, 20)).toBe(0);
    expect(smallestAt(shaped, 80, 20)).toBe(-1); // the notch, where text wraps in
    expect(insideShape(stepped, 80, 60)).toBe(true);
  });

  it("recognises a saved area again, outline included", () => {
    expect(sameRect([1, 2, 3, 4], [1.4, 2, 3, 3.6])).toBe(true);
    expect(sameRect([1, 2, 3, 4], [1, 2, 3, 6])).toBe(false);
    expect(sameRect([1, 2], [1, 2, 3, 4])).toBe(false);
    const region = { page: 1, rect: [0, 0, 10, 10] };
    expect(sameRegion(region, { page: 1, rect: [0, 0, 10, 10] })).toBe(true);
    expect(sameRegion(region, { ...region, shape: [[0, 0], [10, 0], [0, 10]] })).toBe(false);
    expect(sameRegion(region, { page: 2, rect: [0, 0, 10, 10] })).toBe(false);
  });
});
