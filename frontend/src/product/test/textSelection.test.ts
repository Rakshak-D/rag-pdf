import { afterEach, describe, expect, it } from "vitest";
import { bindTextSelection, nearestTextPoint } from "../viewer/textSelection";

/** A text layer whose spans have fixed boxes (jsdom has no layout). */
function layer(lines: Array<{ text: string; left: number; top: number; width: number; height?: number }>): HTMLElement {
  const root = document.createElement("div");
  root.className = "textLayer";
  for (const line of lines) {
    const span = document.createElement("span");
    span.textContent = line.text;
    const height = line.height ?? 17;
    span.getBoundingClientRect = () => ({ left: line.left, top: line.top, right: line.left + line.width, bottom: line.top + height,
      width: line.width, height, x: line.left, y: line.top, toJSON: () => ({}) }) as DOMRect;
    root.append(span);
  }
  document.body.append(root);
  return root;
}

afterEach(() => { document.body.replaceChildren(); });

// Two columns, 27 px line pitch with 10 px gaps between lines, as in the NASA fact sheet.
const page = () => layer([
  { text: "the first time. Within the first", left: 100, top: 100, width: 300 },
  { text: "from the ground.", left: 100, top: 127, width: 105 },
  { text: "Curiosity carries the most", left: 100, top: 180, width: 300 },
  { text: "Mission Overview", left: 440, top: 133, width: 150, height: 21 },
  { text: "The spacecraft launched", left: 440, top: 170, width: 300 },
]);

describe("nearest text for a pointer over empty space", () => {
  it("past the end of a line is the end of that line, not the line above", () => {
    const point = nearestTextPoint(page(), 260, 135);
    expect(point?.node.data).toBe("from the ground.");
    expect(point?.offset).toBe("from the ground.".length);
  });

  it("in the gap between paragraphs is the nearer line of the same column, not a level line in the next column", () => {
    const point = nearestTextPoint(page(), 150, 152);
    expect(point?.node.data).toBe("from the ground.");
  });

  it("left of a line is its start, and near the other column is that column", () => {
    expect(nearestTextPoint(page(), 60, 185)).toEqual({ node: expect.objectContaining({ data: "Curiosity carries the most" }), offset: 0 });
    expect(nearestTextPoint(page(), 430, 175)?.node.data).toBe("The spacecraft launched");
  });

  it("skips empty spans and finds nothing in an empty layer", () => {
    expect(nearestTextPoint(layer([{ text: "   ", left: 0, top: 0, width: 50 }]), 10, 10)).toBeNull();
  });
});

describe("the selection cover", () => {
  it("is added after the text, spread while selecting, and removed with the layer", () => {
    const root = page();
    const unbind = bindTextSelection(root);
    const end = root.querySelector(".endOfContent");
    expect(end).not.toBeNull();
    expect(root.lastElementChild).toBe(end);
    root.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    expect(root.classList.contains("selecting")).toBe(true);
    document.dispatchEvent(new Event("pointerup"));
    expect(root.classList.contains("selecting")).toBe(false);
    unbind();
    expect(root.querySelector(".endOfContent")).toBeNull();
  });
});
