export type DocumentStatus = "queued" | "processing" | "ready" | "failed" | "cancelled";

export interface LibraryDocument {
  id: string;
  title: string;
  filename: string;
  size_bytes: number;
  page_count: number | null;
  status: DocumentStatus;
  stage: "reading" | "embedding" | null;
  progress: number;
  error_code: string | null;
  warnings: string[];
  text_page_count: number;
  chunk_count: number;
  embedding_model: string | null;
  created_at: number;
  updated_at: number;
  indexed_at: number | null;
}

export interface ModelInfo {
  name: string;
  size_bytes: number;
  family: string;
  parameter_size: string;
  quantization: string;
  capabilities: string[];
  context_length: number | null;
}

export interface AppStatus {
  version: string;
  ollama: { reachable: boolean; version: string | null; url: string; error: string | null };
  models: ModelInfo[];
  chat_model: { name: string | null; configured: string | null };
  embedding_model: { name: string | null; configured: string | null };
  recommended: { chat: string; embedding: string };
  library: { documents: number; processing: number };
  storage: { library: string; data: string };
  research_enabled: boolean;
  research_error?: string | null;
}

export interface Settings {
  chat_model: string | null;
  embedding_model: string | null;
  temperature: number;
  context_window: number;
  max_answer_tokens: number;
  sources_per_answer: number;
  keep_alive: string;
}

export interface Source {
  n: number;
  document_id: string;
  document_title: string;
  page: number;
  text: string;
  rects: number[][];
  cited: boolean;
}

export interface Notice {
  code: string;
  document_id?: string;
  document_title?: string;
  message?: string;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  status: "complete" | "streaming" | "stopped" | "failed";
  mode: "general" | "documents" | null;
  model: string | null;
  sources: Source[];
  scope: string[];
  notices: Notice[];
  error_code: string | null;
  created_at: number;
}

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  document_count: number;
  message_count: number;
}

export interface Conversation {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  documents: LibraryDocument[];
  messages: Message[];
}

export type AnswerEvent =
  | { type: "accepted"; user_message_id: string; message_id: string }
  | { type: "start"; message_id: string; mode: "general" | "documents"; model: string; sources: Source[]; notices: Notice[] }
  | { type: "delta"; text: string }
  | { type: "done"; message: Message }
  | { type: "error"; code: string; message: string; message_record?: Message };

export type PullEvent =
  | { type: "progress"; status?: string; total?: number; completed?: number }
  | { type: "done"; name: string }
  | { type: "error"; code: string; message: string };
