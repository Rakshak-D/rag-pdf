import { engineFetch } from "../engine";
import type {
  AnswerEvent,
  AppStatus,
  Card,
  Comparison,
  ComparisonJob,
  ComparisonSummary,
  Conversation,
  ConversationSummary,
  Deck,
  DeckSummary,
  StudyActivity,
  LibraryDocument,
  Note,
  NoteColor,
  NoteKind,
  OutlineEntry,
  Overview,
  PullEvent,
  RegionView,
  VisionStatus,
  MemoryEntry,
  Asked,
  ThinkingChoice,
  SearchResults,
  Settings,
  ToolEvent,
} from "./types";
import type { PageRegion } from "../viewer/regions";

function regionQuery(rect: number[], size: number, shape?: number[][] | null): string {
  const outline = shape?.length ? `&shape=${shape.map((point) => point.join(",")).join(";")}` : "";
  return `rect=${rect.join(",")}&size=${size}${outline}`;
}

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
    response = await engineFetch(path, {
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
    response = await engineFetch(path, {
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
  runtime: (action: "start" | "stop") => request<void>("/api/runtime", { method: "POST", body: JSON.stringify({ action }) }),
  installEncoder: (model: string) => request<void>("/api/generation/compact", { method: "POST", body: JSON.stringify({ model }) }),
  discover: (body: { provider: string; key: string; refresh: boolean; slot: string }) =>
    request<Record<string, string>>("/api/generation/models", { method: "POST", body: JSON.stringify({ ...body, details: true }) }),
  generation: (body: { provider: string; key: string; model: string; slot: string; remove_key?: boolean; authorize_indexing: boolean; authorize_regions: boolean }) =>
    request("/api/generation", { method: "PUT", body: JSON.stringify(body) }),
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

  conversations: (documentId?: string) =>
    request<{ conversations: ConversationSummary[] }>(documentId ? `/api/conversations?document_id=${documentId}` : "/api/conversations")
      .then((value) => value.conversations),
  conversation: (id: string) => request<Conversation>(`/api/conversations/${id}`),
  createConversation: (documentIds: string[] = []) =>
    request<Conversation>("/api/conversations", { method: "POST", body: JSON.stringify({ document_ids: documentIds }) }),
  nameConversation: (id: string) => request<Conversation>(`/api/conversations/${id}/title`, { method: "POST", body: "{}" }),
  renameConversation: (id: string, title: string) =>
    request<Conversation>(`/api/conversations/${id}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  deleteConversation: (id: string) => request<void>(`/api/conversations/${id}`, { method: "DELETE" }),
  setConversationDocuments: (id: string, documentIds: string[]) =>
    request<Conversation>(`/api/conversations/${id}/documents`, { method: "PUT", body: JSON.stringify({ document_ids: documentIds }) }),
  ask: (id: string, content: string, signal: AbortSignal, quote?: Asked | null, thinking?: ThinkingChoice | null) =>
    ndjson<AnswerEvent>(`/api/conversations/${id}/messages`,
      { content, ...(quote ? { quote } : {}), ...(thinking ? { thinking } : {}) }, signal),
  retry: (id: string, signal: AbortSignal) => ndjson<AnswerEvent>(`/api/conversations/${id}/retry`, {}, signal),
  edit: (id: string, messageId: string, content: string, signal: AbortSignal) =>
    ndjson<AnswerEvent>(`/api/conversations/${id}/messages/${messageId}/edit`, { content }, signal),
  exportConversationUrl: (id: string) => `/api/conversations/${id}/export`,

  regions: (id: string, page: number) =>
    request<{ regions: PageRegion[] }>(`/api/documents/${id}/pages/${page}/regions`).then((value) => value.regions),
  region: (id: string, page: number, rect: number[], size = 1024, shape?: number[][] | null) =>
    request<RegionView>(`/api/documents/${id}/pages/${page}/region?${regionQuery(rect, size, shape)}`),
  cropUrl: (id: string, page: number, rect: number[], size = 640, shape?: number[][] | null) =>
    `/api/documents/${id}/pages/${page}/crop?${regionQuery(rect, size, shape)}`,
  memory: () => request<{ enabled: boolean; items: MemoryEntry[] }>("/api/memory"),
  addMemory: (text: string, source: "chat" | "typed") => request<MemoryEntry>("/api/memory", { method: "POST", body: JSON.stringify({ text, source }) }),
  updateMemory: (id: string, changes: { text?: string; enabled?: boolean }) =>
    request<MemoryEntry>(`/api/memory/${id}`, { method: "PATCH", body: JSON.stringify(changes) }),
  deleteMemory: (id: string) => request<void>(`/api/memory/${id}`, { method: "DELETE" }),
  clearMemory: () => request<void>("/api/memory", { method: "DELETE" }),
  memoryExportUrl: () => "/api/memory/export",
  noteImageUrl: (id: string) => `/api/notes/${id}/image`,
  vision: () => request<VisionStatus>("/api/vision"),
  recheckVision: () => request<void>("/api/vision/recheck", { method: "POST", body: "{}" }),
  outline: (id: string) => request<{ outline: OutlineEntry[]; source: string | null; pending: boolean }>(`/api/documents/${id}/outline`),
  coverUrl: (id: string) => `/api/documents/${id}/cover`,

  notes: (params: { document_id?: string; kind?: NoteKind; q?: string } = {}) => {
    const query = new URLSearchParams(Object.entries(params).filter(([, value]) => value) as Array<[string, string]>).toString();
    return request<{ notes: Note[] }>(`/api/notes${query ? `?${query}` : ""}`).then((value) => value.notes);
  },
  createNote: (note: Partial<Note> & { kind: NoteKind }) => request<Note>("/api/notes", { method: "POST", body: JSON.stringify(note) }),
  updateNote: (id: string, changes: { body?: string; color?: NoteColor }) =>
    request<Note>(`/api/notes/${id}`, { method: "PATCH", body: JSON.stringify(changes) }),
  deleteNote: (id: string) => request<void>(`/api/notes/${id}`, { method: "DELETE" }),
  exportNotesUrl: (documentId?: string) => `/api/notes/export${documentId ? `?document_id=${documentId}` : ""}`,

  search: (q: string, scope = "all", signal?: AbortSignal, preview = false) =>
    request<SearchResults>(`/api/search?q=${encodeURIComponent(q)}&scope=${scope}${preview ? "&preview=1" : ""}`, signal ? { signal } : {}),

  overview: (id: string) => request<{ overview: Overview | null }>(`/api/documents/${id}/overview`).then((value) => value.overview),
  makeOverview: (id: string, signal: AbortSignal) => ndjson<ToolEvent<Overview>>(`/api/documents/${id}/overview`, {}, signal),

  decks: () => request<{ decks: DeckSummary[]; due: number }>("/api/decks"),
  deck: (id: string) => request<Deck>(`/api/decks/${id}`),
  makeDeck: (body: { document_ids: string[]; note_ids?: string[]; title?: string; count?: number }, signal: AbortSignal) =>
    ndjson<ToolEvent<Deck>>("/api/decks", body, signal),
  addCard: (body: Record<string, unknown>) =>
    request<{ deck_id: string; card: Card }>("/api/cards", { method: "POST", body: JSON.stringify(body) }),
  renameDeck: (id: string, title: string) => request<Deck>(`/api/decks/${id}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  deleteDeck: (id: string) => request<void>(`/api/decks/${id}`, { method: "DELETE" }),
  editCard: (deckId: string, cardId: string, changes: { front?: string; back?: string }) =>
    request<Card>(`/api/decks/${deckId}/cards/${cardId}`, { method: "PATCH", body: JSON.stringify(changes) }),
  deleteCard: (deckId: string, cardId: string) => request<void>(`/api/decks/${deckId}/cards/${cardId}`, { method: "DELETE" }),
  review: (deckId: string, cardId: string, grade: "again" | "hard" | "good" | "easy") =>
    request<Card>(`/api/decks/${deckId}/cards/${cardId}/review`, { method: "POST", body: JSON.stringify({ grade }) }),

  comparisons: () => request<{ comparisons: ComparisonSummary[] }>("/api/comparisons").then((value) => value.comparisons),
  comparison: (id: string) => request<Comparison>(`/api/comparisons/${id}`),
  createComparison: (body: { document_ids: string[]; fields: string[]; title?: string }) =>
    request<Comparison>("/api/comparisons", { method: "POST", body: JSON.stringify(body) }),
  updateComparison: (id: string, changes: { title?: string; fields?: string[]; document_ids?: string[] }) =>
    request<Comparison>(`/api/comparisons/${id}`, { method: "PATCH", body: JSON.stringify(changes) }),
  deleteComparison: (id: string) => request<void>(`/api/comparisons/${id}`, { method: "DELETE" }),
  startComparison: (id: string, options: { refresh?: boolean; cell?: { document_id: string; field: string }; thorough?: boolean;
    replace_edited?: boolean } = {}) =>
    request<ComparisonJob>(`/api/comparisons/${id}/run`, { method: "POST", body: JSON.stringify({ ...options, background: true }) }),
  cancelComparison: (id: string) => request<{ job: ComparisonJob | null }>(`/api/comparisons/${id}/cancel`, { method: "POST", body: "{}" }),
  jobs: () => request<{ jobs: ComparisonJob[] }>("/api/jobs").then((value) => value.jobs),
  setCell: (id: string, cell: { document_id: string; field: string; value: string }) =>
    request<Comparison>(`/api/comparisons/${id}/cells`, { method: "PUT", body: JSON.stringify(cell) }),
  studyActivity: () => request<StudyActivity>(`/api/study/activity?tz=${-new Date().getTimezoneOffset()}`),
  exportComparisonUrl: (id: string, format: "csv" | "md") => `/api/comparisons/${id}/export?format=${format}`,
};

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}
