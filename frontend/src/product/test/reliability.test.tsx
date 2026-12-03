import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { App } from "../App";
import { placeAfter } from "../chat/Markdown";
import { collect, clearCollection, currentCollection, findCollected, uncollect } from "../collect/store";
import { whenDue } from "../study/StudyScreen";
import { anchorAt, pageAt } from "../viewer/readingPosition";
import { documentRecord, installServer, json, status } from "./fakeServer";

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  clearCollection();
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute("open"); };
});

describe("the reading position", () => {
  const pages = [{ page: 1, top: -900, height: 800 }, { page: 2, top: -90, height: 800 }, { page: 3, top: 720, height: 800 }];

  it("is the page under the reading line, not the page that fills most of the view", () => {
    expect(pageAt(pages, 100)).toBe(2);
    expect(pageAt(pages, 730)).toBe(3);
    expect(pageAt([], 100)).toBe(1);
  });

  it("lights the heading that has been reached, not the last heading on the page", () => {
    const anchors = [{ key: "a", page: 1 }, { key: "b", page: 2 }, { key: "c", page: 2 }, { key: "d", page: 3 }];
    const offsets: Record<string, number> = { a: -900, b: -40, c: 500, d: 720 };
    expect(anchorAt(anchors, 100, 2, (anchor) => offsets[anchor.key] ?? null)).toBe("b");
    expect(anchorAt(anchors, 600, 2, (anchor) => offsets[anchor.key] ?? null)).toBe("c");
  });
});

describe("pictures inside an answer", () => {
  it("places each under the first paragraph that cites it, once", () => {
    const text = "Intro without a marker.\n\nThe landing used a sky crane [4].\n\n- The crater [5] is large [4].\n\n`[6]`";
    expect(placeAfter(text, [4, 5, 7])).toEqual([[], [4], [5], []]);
  });
});

describe("collecting", () => {
  const figure = { document_id: "a".repeat(24), page: 1, text: "", rects: [[10, 10, 200, 200]], kind: "figure" as const };

  it("recognises the same picture again, so it is removed and never duplicated", () => {
    expect(collect(figure, "Mars")).toBeNull();
    expect(collect({ ...figure, rects: [[10.2, 10.1, 200, 200]], text: "a caption read later" }, "Mars")).toMatch(/already collected/);
    const found = findCollected(figure);
    expect(found).toBeDefined();
    uncollect(found?.key ?? "");
    expect(currentCollection()).toHaveLength(0);
  });
});

describe("when the next review is", () => {
  const now = new Date(2026, 11, 1, 10, 0).getTime();
  const at = (days: number, hours = 0) => (now + days * 86400000 + hours * 3600000) / 1000;

  it("is said in words", () => {
    expect(whenDue(at(0), now)).toBe("now");
    expect(whenDue(now / 1000 + 600, now)).toBe("in 10 minutes");
    expect(whenDue(at(0, 3), now)).toMatch(/^today at /);
    expect(whenDue(at(1), now)).toBe("tomorrow");
  });
});

describe("practice", () => {
  const card = { id: "k".repeat(20), front: "What is shown?", back: "A crater.", document_id: null, document_title: null, page: null,
    quote: "", rects: [], box: 2, due_at: 4_000_000_000, reviews: 3, lapses: 1, reviewed_at: 1 };
  const summary = { id: "d".repeat(20), title: "Mars cards", document_ids: [], created_at: 1, updated_at: 1, total: 1, due: 0, new: 0,
    difficult: 1, settled: 0, next_due: 4_000_000_000 };

  it("is offered when nothing is due and never records a review", async () => {
    const { calls } = installServer({
      "GET /api/status": () => json(status()),
      "GET /api/documents": () => json({ documents: [documentRecord()] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      "GET /api/jobs": () => json({ jobs: [] }),
      "GET /api/decks": () => json({ decks: [summary], due: 0 }),
      "GET /api/decks/*": () => json({ ...summary, cards: [card] }),
      "GET /api/study/activity": () => json({ days: Array(84).fill(0), forecast: Array(8).fill(0), reviewed_today: 0, streak: 0,
        recall: null, reviews: 0, cards: 1, settled: 0, new: 0, since: null }),
    });
    const user = userEvent.setup();
    render(<MemoryRouter initialEntries={["/study"]}><App /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Nothing is due" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Review \d+ due$/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Practise" }));
    expect(await screen.findByText(/practice, review dates don’t change/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show answer" }));
    await user.click(screen.getByRole("button", { name: /Got it/ }));
    await waitFor(() => expect(calls.some((call) => call.path.endsWith("/review"))).toBe(false));
    expect(calls.filter((call) => call.method !== "GET")).toHaveLength(0);
  });
});
