import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type { Source } from "../api/types";
import { assistantMessage, conversationRecord, documentRecord, installServer, json, ndjson, status } from "./fakeServer";

vi.mock("../viewer/PdfView", () => ({
  PdfView: (props: { label: string; highlight?: { page: number } | null }) => (
    <div data-testid="pdf-view" aria-label={props.label}>page {props.highlight?.page ?? "-"}</div>
  ),
}));

function renderApp(path = "/") {
  return render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
}

const source: Source = {
  n: 1, document_id: "a".repeat(24), document_title: "Mars Facts", page: 2, text: "The drilled rock was 4.2 billion years old.",
  rects: [[50, 600, 300, 640]], cited: true,
};

beforeEach(() => {
  window.localStorage.clear();
  HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) { this.removeAttribute("open"); };
});

describe("first run", () => {
  it("starts with an empty library and explains exactly what is missing", async () => {
    installServer({
      "GET /api/status": () => json(status({ models: [], chat_model: { name: null, configured: null }, embedding_model: { name: null, configured: null } })),
      "GET /api/documents": () => json({ documents: [] }),
      "GET /api/conversations": () => json({ conversations: [] }),
    });
    renderApp();
    expect(await screen.findByRole("button", { name: /Add a PDF to answer from/ })).toBeInTheDocument();
    const setup = await screen.findByRole("region", { name: "Finish setting up" });
    expect(within(setup).getByRole("button", { name: "Install gemma3:4b" })).toBeInTheDocument();
    expect(within(setup).getByRole("button", { name: "Install nomic-embed-text" })).toBeInTheDocument();
    expect(screen.getByText(/No chat model is available/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
  });

  const ollamaDown = () => installServer({
    "GET /api/status": () => json(status({ ollama: { reachable: false, version: null, url: "http://127.0.0.1:11434", error: "ollama_unreachable" } })),
    "GET /api/documents": () => json({ documents: [] }),
    "GET /api/conversations": () => json({ conversations: [] }),
  });

  it("tells the user once, on the home screen, when Ollama is not running", async () => {
    ollamaDown();
    renderApp();
    expect(await screen.findByText("Start Ollama")).toBeInTheDocument();
    expect(screen.getByText(/Ollama is not running\. Choose an answer provider in Settings\./)).toBeInTheDocument();
    expect(screen.getByText(/Ollama is not running\. Choose/)).toHaveClass("visually-hidden");
    expect(screen.queryByText(/Answers and indexing resume when it starts/)).not.toBeInTheDocument();
  });

  it("keeps the global banner on the other screens", async () => {
    ollamaDown();
    renderApp("/library");
    expect(await screen.findByText(/Answers and indexing resume when it starts/)).toBeInTheDocument();
  });
});

describe("unified chat", () => {
  it("answers a general question and keeps a quiet note that it is not from documents", async () => {
    const conversation = conversationRecord();
    const answered = { ...conversation, title: "What is 6 x 7?", messages: [
      { ...assistantMessage({ id: "u".repeat(20), role: "user", content: "What is 6 x 7?", mode: null, model: null }) },
      assistantMessage({ content: "42" }),
    ] };
    let created = false;
    const { calls } = installServer({
      "GET /api/status": () => json(status()),
      "GET /api/documents": () => json({ documents: [] }),
      "GET /api/conversations": () => json({ conversations: created ? [{ ...answered, document_count: 0, message_count: 2 }] : [] }),
      "POST /api/conversations": () => { created = true; return json(conversation, 201); },
      [`GET /api/conversations/${conversation.id}`]: () => json(answered),
      [`POST /api/conversations/${conversation.id}/messages`]: () => ndjson([
        { type: "accepted", user_message_id: "u".repeat(20), message_id: "m".repeat(20) },
        { type: "start", message_id: "m".repeat(20), mode: "general", model: "gemma4:e2b", sources: [], notices: [] },
        { type: "delta", text: "4" }, { type: "delta", text: "2" },
        { type: "done", message: assistantMessage({ content: "42" }) },
      ]),
    });
    renderApp();
    const input = await screen.findByLabelText("Message");
    await userEvent.type(input, "What is 6 x 7?{Enter}");
    expect(await screen.findByText("42")).toBeInTheDocument();
    // No sentence above the answer; the origin stays available beside it, and it never claims documents.
    expect(screen.queryByText(/General answer, not from your documents/)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("img", { name: /^General answer, not from your documents/ })).toBeInTheDocument());
    expect(screen.queryByText("From your documents")).not.toBeInTheDocument();
    const post = calls.find((call) => call.method === "POST" && call.path.endsWith("/messages"));
    expect(post?.headers.get("X-RAG-PDF")).toBe("1");
    expect(post?.body).toEqual({ content: "What is 6 x 7?" });
    expect(await screen.findByRole("link", { name: /What is 6 x 7\?/ })).toBeInTheDocument();
  });

  it("shows grounded answers with citations that open the original page", async () => {
    const doc = documentRecord();
    const conversation = conversationRecord({ title: "Rock age", documents: [doc], messages: [
      assistantMessage({ id: "u".repeat(20), role: "user", content: "How old is the rock?", mode: null }),
      assistantMessage({ mode: "documents", content: "It was 4.2 billion years old [1].", sources: [source] }),
    ] });
    installServer({
      "GET /api/status": () => json(status()),
      "GET /api/documents": () => json({ documents: [doc] }),
      "GET /api/conversations": () => json({ conversations: [{ ...conversation, document_count: 1, message_count: 2 }] }),
      [`GET /api/conversations/${conversation.id}`]: () => json(conversation),
    });
    renderApp(`/c/${conversation.id}`);
    expect(await screen.findByText("From your documents")).toBeInTheDocument();
    expect(screen.getByText("1 cited")).toBeInTheDocument();
    const citation = screen.getByRole("button", { name: "Source 1: Mars Facts, page 2" });
    citation.focus();
    await userEvent.click(citation);
    const panel = await screen.findByRole("complementary", { name: /Mars Facts/ });
    expect(within(panel).getByText("The drilled rock was 4.2 billion years old.")).toBeInTheDocument();
    expect(await within(panel).findByTestId("pdf-view")).toHaveTextContent("page 2"); // PDF.js loads on first use
    expect(within(panel).getByRole("link", { name: /Open full document/ })).toHaveAttribute("href", `/documents/${doc.id}?page=2`);
    await userEvent.click(within(panel).getByRole("button", { name: "Close source" }));
    await waitFor(() => expect(citation).toHaveFocus()); // focus returns to the citation that opened it
  });

  it("explains documents that were not searched and missing citations", async () => {
    const conversation = conversationRecord({ messages: [
      assistantMessage({ id: "u".repeat(20), role: "user", content: "Q", mode: null }),
      assistantMessage({ mode: "documents", content: "Something.", sources: [{ ...source, cited: false }], notices: [
        { code: "document_processing", document_id: "b".repeat(24), document_title: "Hubble" }, { code: "no_citations" },
      ] }),
    ] });
    installServer({
      "GET /api/status": () => json(status()),
      "GET /api/documents": () => json({ documents: [] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      [`GET /api/conversations/${conversation.id}`]: () => json(conversation),
    });
    renderApp(`/c/${conversation.id}`);
    expect(await screen.findByText(/“Hubble” was not searched because it is still being prepared/)).toBeInTheDocument();
    expect(screen.getByText(/cites none of the passages/)).toBeInTheDocument();
  });

  it("uploads from the composer and attaches the new document to the draft", async () => {
    const doc = documentRecord({ status: "queued", progress: 0, chunk_count: 0, embedding_model: null });
    let documents: unknown[] = [];
    const { calls } = installServer({
      "GET /api/status": () => json(status()),
      "GET /api/documents": () => json({ documents }),
      "GET /api/conversations": () => json({ conversations: [] }),
      "POST /api/documents": () => { documents = [doc]; return json({ document: doc, created: true }, 201); },
    });
    const { container } = renderApp();
    await screen.findByLabelText("Message");
    const input = container.querySelector<HTMLInputElement>(".composer input[type=file]")!;
    const file = new File(["%PDF-1.7"], "mars report.pdf", { type: "application/pdf" });
    await act(async () => { fireEvent.change(input, { target: { files: [file] } }); });
    const chips = await screen.findByRole("list", { name: "Documents in this conversation" });
    expect(await within(chips).findByText("Mars Facts")).toBeInTheDocument();
    expect(within(chips).getByText("Queued")).toBeInTheDocument();
    const upload = calls.find((call) => call.method === "POST" && call.path === "/api/documents");
    expect(upload?.headers.get("X-Filename")).toBe("mars%20report.pdf");
    expect(screen.getByLabelText("Message")).toHaveAttribute("placeholder", "Ask about “Mars Facts”");
  });
});

describe("library", () => {
  it("lists documents with plain-language status and confirms removal", async () => {
    const ready = documentRecord();
    const failed = documentRecord({ id: "b".repeat(24), title: "Locked report", status: "failed", error_code: "password_protected" });
    let documents = [ready, failed];
    const { calls } = installServer({
      "GET /api/status": () => json(status()),
      "GET /api/documents": () => json({ documents }),
      "GET /api/conversations": () => json({ conversations: [] }),
      [`DELETE /api/documents/${failed.id}`]: () => { documents = [ready]; return new Response(null, { status: 204 }); },
    });
    renderApp("/library");
    expect(await screen.findByRole("link", { name: "Mars Facts" })).toBeInTheDocument();
    expect(screen.getByText(/password-protected/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Options for Locked report" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Remove from library" }));
    await userEvent.click(await screen.findByRole("button", { name: "Remove" }));
    await waitFor(() => expect(calls.some((call) => call.method === "DELETE")).toBe(true));
    await waitFor(() => expect(screen.queryByText("Locked report")).not.toBeInTheDocument());
  });

  it("shows an inviting empty state for a fresh library", async () => {
    installServer({
      "GET /api/status": () => json(status()),
      "GET /api/documents": () => json({ documents: [] }),
      "GET /api/conversations": () => json({ conversations: [] }),
    });
    renderApp("/library");
    expect(await screen.findByRole("button", { name: /Add your first PDF/ })).toBeInTheDocument();
  });
});

describe("settings", () => {
  it("asks before a search-model change re-indexes documents", async () => {
    const { calls } = installServer({
      "GET /api/status": () => json(status({ search_models: [...status().search_models!, { name: "mxbai-embed-large:latest", size_bytes: 6e8, parameter_size: "335M", text: true, pictures: false, multimodal: false, experimental: false }] })),
      "GET /api/documents": () => json({ documents: [documentRecord()] }),
      "GET /api/conversations": () => json({ conversations: [] }),
      "GET /api/settings": () => json({ chat_model: null, embedding_model: "nomic-embed-text:latest", temperature: 0.3, context_window: 8192, max_answer_tokens: 1024, sources_per_answer: 8, keep_alive: "5m" }),
      "PUT /api/settings": (request) => json({ chat_model: null, embedding_model: (request.body as { embedding_model: string }).embedding_model, temperature: 0.3, context_window: 8192, max_answer_tokens: 1024, sources_per_answer: 8, keep_alive: "5m" }),
    });
    renderApp("/settings");
    const select = await screen.findByRole("combobox", { name: "Search model" });
    await waitFor(() => expect(select).not.toBeDisabled());
    await userEvent.click(select);
    await userEvent.click(await screen.findByRole("option", { name: /mxbai-embed-large/ }));
    expect(await screen.findByText(/re-indexed with the new model in the background\. Search keeps using the current index/)).toBeInTheDocument();
    expect(calls.some((call) => call.method === "PUT")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Change and re-index" }));
    await waitFor(() => expect(calls.find((call) => call.method === "PUT")?.body).toEqual({ embedding_model: "mxbai-embed-large:latest" }));
  });
});
