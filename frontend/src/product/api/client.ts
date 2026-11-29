import type {
  AnswerEvent,
  AppStatus,
  Conversation,
  ConversationSummary,
  LibraryDocument,
  PullEvent,
  Settings,
} from "./types";

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message || code);
    this.code = code;
    this.status = status;
  }
}

const CLIENT_HEADER = { "X-RAG-PDF": "1" } as const;

async function failure(response: Response): Promise<ApiError> {
  try {
    const body = (await response.json()) as { error?: { code?: string; message?: string } };
    return new ApiError(body.error?.code ?? "request_failed", body.error?.message ?? "", response.status);
  } catch {
    return new ApiError("request_failed", "", response.status);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: { ...CLIENT_HEADER, ...(init.body && typeof init.body === "string" ? { "Content-Type": "application/json" } : {}), ...init.headers },
      credentials: "same-origin",
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("server_unreachable", "RAG-PDF is not responding. Check that it is still running.", 0);
  }
  if (!response.ok) throw await failure(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

async function* ndjson<T>(path: string, body: unknown, signal: AbortSignal): AsyncGenerator<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { ...CLIENT_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify(body ?? {}),
      signal,
      credentials: "same-origin",
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("server_unreachable", "RAG-PDF is not responding. Check that it is still running.", 0);
  }
  if (!response.ok) throw await failure(response);
  if (!response.body) throw new ApiError("stream_unavailable", "The answer could not be streamed.", response.status);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let newline = buffer.indexOf("\n");
      while (newline >= 0) {
        const line = buffer.slice(0, newline).trim();
        buffer = buffer.slice(newline + 1);
        if (line) yield JSON.parse(line) as T;
        newline = buffer.indexOf("\n");
      }
    }
    const rest = (buffer + decoder.decode()).trim();
    if (rest) yield JSON.parse(rest) as T;
  } finally {
    reader.releaseLock();
  }
}

export const api = {
  status: () => request<AppStatus>("/api/status"),
  settings: () => request<Settings>("/api/settings"),
  updateSettings: (changes: Partial<Settings>) => request<Settings>("/api/settings", { method: "PUT", body: JSON.stringify(changes) }),
  pullModel: (name: string, signal: AbortSignal) => ndjson<PullEvent>("/api/models/pull", { name }, signal),

  documents: () => request<{ documents: LibraryDocument[] }>("/api/documents").then((value) => value.documents),
  document: (id: string) => request<LibraryDocument>(`/api/documents/${id}`),
  renameDocument: (id: string, title: string) =>
    request<LibraryDocument>(`/api/documents/${id}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  deleteDocument: (id: string) => request<void>(`/api/documents/${id}`, { method: "DELETE" }),
  retryDocument: (id: string) => request<LibraryDocument>(`/api/documents/${id}/retry`, { method: "POST" }),
  cancelDocument: (id: string) => request<LibraryDocument>(`/api/documents/${id}/cancel`, { method: "POST" }),
  pageText: (id: string, page: number) => request<{ page: number; text: string }>(`/api/documents/${id}/pages/${page}/text`),
  fileUrl: (id: string) => `/api/documents/${id}/file`,
  upload: (file: File, signal?: AbortSignal) =>
    request<{ document: LibraryDocument; created: boolean }>("/api/documents", {
      method: "POST",
      body: file,
      headers: { "Content-Type": "application/pdf", "X-Filename": encodeURIComponent(file.name) },
      ...(signal ? { signal } : {}),
    }),

  conversations: () =>
    request<{ conversations: ConversationSummary[] }>("/api/conversations").then((value) => value.conversations),
  conversation: (id: string) => request<Conversation>(`/api/conversations/${id}`),
  createConversation: (documentIds: string[] = []) =>
    request<Conversation>("/api/conversations", { method: "POST", body: JSON.stringify({ document_ids: documentIds }) }),
  renameConversation: (id: string, title: string) =>
    request<Conversation>(`/api/conversations/${id}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  deleteConversation: (id: string) => request<void>(`/api/conversations/${id}`, { method: "DELETE" }),
  setConversationDocuments: (id: string, documentIds: string[]) =>
    request<Conversation>(`/api/conversations/${id}/documents`, { method: "PUT", body: JSON.stringify({ document_ids: documentIds }) }),
  ask: (id: string, content: string, signal: AbortSignal) =>
    ndjson<AnswerEvent>(`/api/conversations/${id}/messages`, { content }, signal),
  retry: (id: string, signal: AbortSignal) => ndjson<AnswerEvent>(`/api/conversations/${id}/retry`, {}, signal),
};

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}
