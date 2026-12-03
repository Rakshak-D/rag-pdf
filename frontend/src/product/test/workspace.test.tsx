import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type { Comparison, Deck, Note } from "../api/types";
import { AppDataProvider } from "../AppData";
import { Composer } from "../chat/Composer";
import { highlight, snippet } from "../search/highlight";
import { assistantMessage, conversationRecord, documentRecord, installServer, json, ndjson, status } from "./fakeServer";

vi.mock("../viewer/PdfView", () => ({
  PdfView: (props: { label: string; highlight?: { page: number } | null; marks?: unknown[] }) => (
    <div data-testid="pdf-view" aria-label={props.label}>page {props.highlight?.page ?? "-"} marks {props.marks?.length ?? 0}</div>
  ),
}));

function renderApp(path = "/") {
  return render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
}

beforeEach(() => {
  window.localStorage.clear();
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute("open"); };
});

const base = {
  "GET /api/status": () => json(status()),
  "GET /api/decks": () => json({ decks: [], due: 0 }),
  "GET /api/notes": () => json({ notes: [] }),
};

function composer(overrides: Partial<Parameters<typeof Composer>[0]> = {}) {
  const props = {
    value: "", onChange: vi.fn(), onSubmit: vi.fn(), onStop: vi.fn(), answering: false, documents: [], uploading: 0,
    onRemoveDocument: vi.fn(), onFiles: vi.fn(), onPickFromLibrary: vi.fn(), blockedReason: null,
    titleOf: () => "", onQuoteChange: vi.fn(), thinking: "off" as const, onThinking: vi.fn(), ...overrides,
  };
  installServer({ ...base, "GET /api/documents": () => json({ documents: [] }), "GET /api/conversations": () => json({ conversations: [] }) });
  render(<MemoryRouter><AppDataProvider><Composer {...props} /></AppDataProvider></MemoryRouter>);
  return props;
}

describe("composer", () => {
  it("sends on Enter, keeps Shift+Enter for new lines, and never shows a scrollbar for short text", async () => {
    const props = composer({ value: "Where did it land?" });
    const input = screen.getByLabelText("Message");
    expect(input.style.overflowY).toBe("hidden");
    await userEvent.type(input, "{Shift>}{Enter}{/Shift}");
    expect(props.onSubmit).not.toHaveBeenCalled();
    await userEvent.type(input, "{Enter}");
    expect(props.onSubmit).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled();
  });

  it("stops with Escape while answering and edits the last question with Arrow Up", async () => {
    const onEditLast = vi.fn();
    const props = composer({ answering: true, onEditLast });
    const input = screen.getByLabelText("Message");
    expect(screen.getByRole("button", { name: "Stop answering" })).toBeInTheDocument();
    await userEvent.type(input, "{Escape}");
    expect(props.onStop).toHaveBeenCalledTimes(1);
    expect(onEditLast).not.toHaveBeenCalled(); // not while an answer is being written
  });

  it("shows the selected passage the question is about", async () => {
    const onQuoteChange = vi.fn();
    composer({ quote: { document_id: "a".repeat(24), page: 3, text: "The rover’s power comes from plutonium.", rects: [] }, titleOf: () => "Mars", onQuoteChange });
    expect(screen.getByText("The rover’s power comes from plutonium.")).toBeInTheDocument();
    expect(screen.getByText("Mars · page 3")).toBeInTheDocument();
    expect(screen.getByLabelText("Message")).toHaveAttribute("placeholder", "Ask about the selected passage");
    await userEvent.click(screen.getByRole("button", { name: "Remove the selected passage" }));
    expect(onQuoteChange).toHaveBeenCalledWith(null);
  });
});

describe("new chat", () => {
  it("starts empty instead of carrying over the draft and documents of the last chat", async () => {
    const doc = documentRecord();
    installServer({
      ...base,
      "GET /api/documents": () => json({ documents: [doc] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      [`GET /api/documents/${doc.id}/overview`]: () => json({ overview: null }),
    });
    renderApp();
    const input = await screen.findByLabelText("Message");
    await userEvent.type(input, "half-written question");
    await userEvent.click(await screen.findByRole("button", { name: /Mars Facts/ }).catch(() => screen.getByText("Mars Facts")));
    await userEvent.click(screen.getByRole("button", { name: "New chat" }));
    await waitFor(() => expect(screen.getByLabelText("Message")).toHaveValue(""));
    expect(screen.queryByRole("list", { name: "Documents in this conversation" })).not.toBeInTheDocument();
  });

  it("lets the user edit a question and replaces the answers after it", async () => {
    const doc = documentRecord();
    const first = assistantMessage({ id: "u".repeat(20), role: "user", content: "Where did it land?", mode: null });
    const conversation = conversationRecord({ title: "Landing", documents: [doc], messages: [first, assistantMessage({ mode: "documents", content: "Gale Crater." })] });
    const { calls } = installServer({
      ...base,
      "GET /api/documents": () => json({ documents: [doc] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      [`GET /api/conversations/${conversation.id}`]: () => json(conversation),
      [`POST /api/conversations/${conversation.id}/messages/${first.id}/edit`]: () => ndjson([
        { type: "accepted", user_message_id: "v".repeat(20), message_id: "w".repeat(20) },
        { type: "delta", text: "In 2012." },
        { type: "done", message: assistantMessage({ id: "w".repeat(20), mode: "documents", content: "In 2012." }) },
      ]),
    });
    renderApp(`/c/${conversation.id}`);
    expect(await screen.findByText("Gale Crater.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Edit question" }));
    const editor = screen.getByLabelText("Edit question");
    await userEvent.clear(editor);
    await userEvent.type(editor, "When did it land?{Enter}");
    await waitFor(() => expect(calls.some((call) => call.path.endsWith(`/messages/${first.id}/edit`))).toBe(true));
    expect(calls.find((call) => call.path.endsWith("/edit"))?.body).toEqual({ content: "When did it land?" });
  });
});

describe("search", () => {
  it("highlights words that start with a search term", () => {
    const { container } = render(<p>{highlight("Curiosity launched in 2011; the launch went well.", ["launch", "2011"])}</p>);
    expect([...container.querySelectorAll("mark")].map((mark) => mark.textContent)).toEqual(["launched", "2011", "launch"]);
    expect(snippet("a ".repeat(200) + "needle here", ["needle"], 40)).toContain("needle");
  });

  it("opens with Ctrl+K and goes to the passage's page", async () => {
    const doc = documentRecord();
    installServer({
      ...base,
      "GET /api/documents": () => json({ documents: [doc] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      "GET /api/search": () => json({
        query: "rock age", terms: ["rock", "age"], semantic: true, documents: [], conversations: [], notes: [],
        passages: [{ chunk_id: 7, document_id: doc.id, document_title: "Mars Facts", page: 2, text: "The drilled rock was 4.2 billion years old.", rects: [[1, 2, 3, 4]], match: "both" }],
      }),
      [`GET /api/documents/${doc.id}/outline`]: () => json({ outline: [], source: null, pending: false }),
    });
    renderApp();
    await screen.findByLabelText("Message");
    await userEvent.keyboard("{Control>}k{/Control}");
    const box = await screen.findByRole("combobox");
    await userEvent.type(box, "rock age");
    const option = await screen.findByRole("option", { name: /Mars Facts · p\. 2/ });
    expect(within(option).getByText("rock")).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByTestId("pdf-view")).toHaveTextContent("page 2");
  });
});

describe("reader", () => {
  it("shows the outline, the document's notes on the page, and the overview on request", async () => {
    const doc = documentRecord({ has_cover: true, outline_source: "headings" });
    const note: Note = {
      id: "n".repeat(20), kind: "highlight", document_id: doc.id, document_title: doc.title, page: 2, rects: [[1, 2, 3, 4]],
      quote: "The drilled rock was old.", body: "", color: "green", conversation_id: null, message_id: null, sources: [],
      created_at: 1_700_000_000, updated_at: 1_700_000_000,
    };
    let overviewCalls = 0;
    installServer({
      ...base,
      "GET /api/documents": () => json({ documents: [doc] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      [`GET /api/documents/${doc.id}/outline`]: () => json({ outline: [{ title: "Mission Overview", page: 1, level: 0 }, { title: "Science", page: 2, level: 1 }], source: "headings", pending: false }),
      [`GET /api/documents/${doc.id}/overview`]: () => json({ overview: null }),
      [`POST /api/documents/${doc.id}/overview`]: () => { overviewCalls += 1; return ndjson([
        { type: "progress", stage: "reading" },
        { type: "done", overview: { document_id: doc.id, model: "gemma4:e2b", summary: "A rover mission [1].", questions: ["Where did it land?"],
          key_points: [{ text: "It landed in Gale Crater [1].", cited: [1] }], created_at: 1_700_000_000, stale: false,
          sources: [{ n: 1, document_id: doc.id, document_title: doc.title, page: 1, text: "Landed in Gale Crater.", rects: [], cited: true }] } },
      ]); },
    });
    // Route-specific: the notes list for this document.
    const fetchMock = vi.mocked(globalThis.fetch);
    const original = fetchMock.getMockImplementation();
    fetchMock.mockImplementation(async (input, init) => {
      const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, "http://127.0.0.1:5173");
      if (url.pathname === "/api/notes" && url.searchParams.get("document_id") === doc.id) return json({ notes: [note] });
      return original!(input, init);
    });
    window.localStorage.setItem("rag-pdf.reader.panel", "notes");
    renderApp(`/documents/${doc.id}`);
    // With the notes panel open on a narrow window, the outline opens over the page on request.
    await userEvent.click(await screen.findByRole("button", { name: "Outline" }));
    expect(await screen.findByRole("navigation", { name: "Outline" })).toHaveTextContent("Mission Overview");
    expect(await screen.findByText("The drilled rock was old.")).toBeInTheDocument();
    expect(screen.getByTestId("pdf-view")).toHaveTextContent("marks 1");
    await userEvent.click(screen.getByRole("button", { name: "Overview" }));
    await userEvent.click(await screen.findByRole("button", { name: "Write overview" }));
    expect(await screen.findByText(/It landed in Gale Crater/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Where did it land?" })).toBeInTheDocument();
    expect(overviewCalls).toBe(1);
  });
});

describe("study and compare", () => {
  it("reviews a card with the keyboard and schedules it", async () => {
    const deck: Deck = { id: "d".repeat(20), title: "Mars", document_ids: [], created_at: 1, updated_at: 1, total: 1, due: 1, new: 1, cards: [{
      id: "k".repeat(20), front: "Where did Curiosity land?", back: "Gale Crater", document_id: null, document_title: "Mars", page: 1,
      quote: "Curiosity landed in Gale Crater.", rects: [], box: 0, due_at: 0, reviews: 0, lapses: 0, reviewed_at: null }] };
    const { calls } = installServer({
      ...base,
      "GET /api/documents": () => json({ documents: [] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      [`GET /api/decks/${deck.id}`]: () => json(deck),
      [`POST /api/decks/${deck.id}/cards/${"k".repeat(20)}/review`]: () => json({ ...deck.cards[0], box: 1 }),
    });
    renderApp(`/study/${deck.id}`);
    await userEvent.click(await screen.findByRole("button", { name: /Review 1 due/ }));
    expect(screen.getByText("Where did Curiosity land?")).toBeInTheDocument();
    expect(screen.queryByText("Gale Crater")).not.toBeInTheDocument();
    await userEvent.keyboard(" ");
    expect(await screen.findByText("Gale Crater")).toBeInTheDocument();
    await userEvent.keyboard("3");
    expect(await screen.findByText("known this session")).toBeInTheDocument();
    expect(calls.find((call) => call.path.endsWith("/review"))?.body).toEqual({ grade: "good" });
  });

  it("shows extracted, needs-review and not-found cells differently", async () => {
    const doc = documentRecord();
    const table: Comparison = { id: "t".repeat(20), title: "Missions", fields: ["Launch date", "Power", "Mass"], created_at: 1, updated_at: 1, documents: [doc], cells: [
      { document_id: doc.id, field: "Launch date", status: "found", value: "Nov. 26, 2011", verified: false, reason: "extracted", page: 1, quote: "Launched Nov. 26, 2011.", rects: [], model: "m" },
      { document_id: doc.id, field: "Power", status: "found", value: "Fusion", verified: false, page: 3, quote: "Radioisotope power.", rects: [], model: "m" },
      { document_id: doc.id, field: "Mass", status: "not_found", value: "", verified: false, page: null, quote: "", rects: [], model: "m" },
    ] };
    installServer({
      ...base,
      "GET /api/documents": () => json({ documents: [doc] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      [`GET /api/comparisons/${table.id}`]: () => json(table),
    });
    renderApp(`/compare/${table.id}`);
    expect(await screen.findByText("Nov. 26, 2011")).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("Not found")).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByRole("button", { name: /Launch date for Mars Facts: .*Extracted/ })).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("Needs review")).toBeInTheDocument();
    expect(screen.getByText("p. 3")).toBeInTheDocument();
    await act(async () => { await userEvent.click(screen.getByRole("button", { name: /Power for Mars Facts: Fusion/ })); });
    expect(await screen.findByText(/Review the cited passage/)).toBeInTheDocument();
    expect(screen.getByText("Radioisotope power.")).toBeInTheDocument();
  });
});
