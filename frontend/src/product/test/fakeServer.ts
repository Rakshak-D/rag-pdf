import { vi } from "vitest";
import type { AppStatus, Conversation, LibraryDocument, Message } from "../api/types";

type Handler = (request: { method: string; path: string; body: unknown; headers: Headers }) => Response | Promise<Response>;

export function json(value: unknown, status = 200): Response {
  return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
}

export function ndjson(events: unknown[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const event of events) controller.enqueue(encoder.encode(`${JSON.stringify(event)}\n`));
      controller.close();
    },
  });
  return new Response(stream, { status: 200, headers: { "Content-Type": "application/x-ndjson" } });
}

export function status(overrides: Partial<AppStatus> = {}): AppStatus {
  return {
    version: "1.0.0",
    ollama: { reachable: true, version: "0.40.0", url: "http://127.0.0.1:11434", error: null },
    models: [
      { name: "gemma4:e2b", size_bytes: 7e9, family: "gemma4", parameter_size: "5.1B", quantization: "Q4", capabilities: ["completion"], context_length: 8192 },
      { name: "nomic-embed-text:latest", size_bytes: 2.7e8, family: "nomic-bert", parameter_size: "137M", quantization: "F16", capabilities: ["embedding"], context_length: 2048 },
    ],
    chat_model: { name: "gemma4:e2b", configured: null },
    embedding_model: { name: "nomic-embed-text:latest", configured: "nomic-embed-text:latest" },
    recommended: { chat: "gemma3:4b", embedding: "nomic-embed-text" },
    search_models: [
      { name: "nomic-embed-text:latest", size_bytes: 2.7e8, parameter_size: "137M", text: true, pictures: false, multimodal: false, experimental: false },
    ],
    library: { documents: 0, processing: 0 },
    storage: { library: "C:/rag-pdf/data/library", data: "C:/rag-pdf/.local-state/app" },
    research_enabled: false,
    ...overrides,
  };
}

export function documentRecord(overrides: Partial<LibraryDocument> = {}): LibraryDocument {
  return {
    id: "a".repeat(24), title: "Mars Facts", filename: "mars.pdf", size_bytes: 120_000, page_count: 4, status: "ready",
    stage: null, progress: 1, error_code: null, warnings: [], text_page_count: 4, chunk_count: 12,
    embedding_model: "nomic-embed-text:latest", created_at: 1_700_000_000, updated_at: 1_700_000_000, indexed_at: 1_700_000_100,
    has_cover: false, outline_source: null,
    ...overrides,
  };
}

export function conversationRecord(overrides: Partial<Conversation> = {}): Conversation {
  return { id: "c".repeat(20), title: "New conversation", created_at: 1_700_000_000, updated_at: 1_700_000_000, documents: [], messages: [], ...overrides };
}

export function assistantMessage(overrides: Partial<Message> = {}): Message {
  return {
    id: "m".repeat(20), role: "assistant", content: "An answer.", status: "complete", mode: "general", model: "gemma4:e2b",
    sources: [], scope: [], notices: [], error_code: null, created_at: 1_700_000_000, ...overrides,
  };
}

/** Install a fetch router; unmatched requests fail the test loudly. */
export function installServer(routes: Record<string, Handler>) {
  const calls: Array<{ method: string; path: string; body: unknown; headers: Headers }> = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, "http://127.0.0.1:5173");
    const method = (init.method ?? "GET").toUpperCase();
    let body: unknown = init.body;
    if (typeof body === "string") { try { body = JSON.parse(body); } catch { /* keep raw */ } }
    const request = { method, path: url.pathname, body, headers: new Headers(init.headers) };
    calls.push(request);
    const handler = routes[`${method} ${url.pathname}`] ?? Object.entries(routes).find(([key]) => {
      const [routeMethod, pattern] = key.split(" ");
      return routeMethod === method && pattern?.includes("*") && new RegExp(`^${pattern.replace(/\*/g, "[^/]+")}$`).test(url.pathname);
    })?.[1];
    if (!handler) throw new Error(`Unexpected request ${method} ${url.pathname}`);
    return handler(request);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}
