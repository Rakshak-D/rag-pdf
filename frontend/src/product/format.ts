import type { LibraryDocument } from "./api/types";
import { ApiError } from "./api/client";

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

const dayFormat = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const yearFormat = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" });
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

export function formatDate(seconds: number, now = Date.now()): string {
  const date = new Date(seconds * 1000);
  const today = new Date(now);
  if (date.toDateString() === today.toDateString()) return `Today, ${timeFormat.format(date)}`;
  const yesterday = new Date(now - 86_400_000);
  if (date.toDateString() === yesterday.toDateString()) return "Yesterday";
  return date.getFullYear() === today.getFullYear() ? dayFormat.format(date) : yearFormat.format(date);
}

export function conversationGroup(seconds: number, now = Date.now()): string {
  const start = new Date(now);
  start.setHours(0, 0, 0, 0);
  const at = seconds * 1000;
  if (at >= start.getTime()) return "Today";
  if (at >= start.getTime() - 86_400_000) return "Yesterday";
  if (at >= start.getTime() - 6 * 86_400_000) return "Previous 7 days";
  if (at >= start.getTime() - 29 * 86_400_000) return "Previous 30 days";
  return "Older";
}

const DOCUMENT_ERRORS: Record<string, string> = {
  unreadable_pdf: "This file could not be read as a PDF.",
  password_protected: "This PDF is password-protected. Remove the password and add it again.",
  empty_pdf: "This PDF has no pages.",
  too_many_pages: "This PDF has more pages than RAG-PDF supports.",
  pdf_too_complex: "This PDF needed more memory than allowed to read safely.",
  extraction_timeout: "Reading this PDF took too long and was stopped.",
  extraction_failed: "This PDF could not be read.",
  sandbox_unavailable: "Windows could not start the PDF reader with its required protections. Ask your administrator to check restricted process and Job Object support, then retry.",
  document_file_missing: "The PDF file is missing from the library folder.",
  indexing_failed: "Something went wrong while preparing this document.",
  model_cannot_embed: "The selected embedding model cannot index documents. Choose another in Settings.",
  model_error: "Ollama reported an error while indexing.",
  embedding_invalid: "Ollama returned an unexpected response while indexing.",
};

const WAITING: Record<string, string> = {
  ollama_unreachable: "Waiting for Ollama to start",
  ollama_timeout: "Waiting for Ollama to respond",
  embedding_model_unavailable: "Waiting for an embedding model",
  insufficient_memory: "Waiting for free memory",
};

export interface DocumentState {
  tone: "ready" | "working" | "waiting" | "error" | "muted";
  label: string;
  detail?: string;
  progress?: number;
}

export function documentState(doc: LibraryDocument): DocumentState {
  if (doc.status === "ready") {
    if (doc.chunk_count === 0) {
      return { tone: "muted", label: "No searchable text", detail: doc.warnings.includes("no_text_layer")
        ? "This looks like a scanned PDF. You can read it, but its text cannot be searched." : "This PDF contains no text that can be searched." };
    }
    return { tone: "ready", label: "Ready" };
  }
  if (doc.status === "failed") return { tone: "error", label: "Couldn’t prepare", detail: DOCUMENT_ERRORS[doc.error_code ?? ""] ?? "This PDF could not be prepared." };
  if (doc.status === "cancelled") return { tone: "muted", label: "Stopped", detail: "Preparation was stopped." };
  if (doc.status === "queued" && doc.error_code && WAITING[doc.error_code]) {
    return { tone: "waiting", label: WAITING[doc.error_code] ?? "Waiting", detail: "Preparation continues automatically." };
  }
  if (doc.status === "queued") return { tone: "working", label: "Queued", progress: 0 };
  const percent = Math.round(doc.progress * 100);
  return { tone: "working", label: doc.stage === "reading" ? "Reading pages" : `Indexing ${percent}%`, progress: doc.progress };
}

export function isSearchable(doc: LibraryDocument, embeddingModel: string | null): boolean {
  return doc.status === "ready" && doc.chunk_count > 0 && embeddingModel !== null && doc.embedding_model === embeddingModel;
}

const API_ERRORS: Record<string, string> = {
  server_unreachable: "RAG-PDF is not responding. Check that it is still running.",
  file_too_large: "This file is larger than the upload limit.",
  not_a_pdf: "Only PDF files can be added.",
  file_empty: "This file is empty.",
  ollama_unreachable: "Ollama is not running. Start Ollama and try again.",
  ollama_timeout: "Ollama did not respond in time.",
  no_chat_model: "No chat model is installed. Install one in Settings.",
  chat_model_missing: "The selected chat model is no longer installed. Choose another in Settings.",
  insufficient_memory: "There is not enough free memory to load the model. Close other applications or choose a smaller model.",
  generation_timeout: "The model stopped responding.",
  answer_timeout: "The answer took too long and was stopped.",
  model_not_installed: "That model is not installed in Ollama.",
  busy: "Another answer is still being written. Try again in a moment.",
  conversation_not_found: "This conversation no longer exists.",
  document_not_found: "This document is no longer in the library.",
  host_rejected: "This request was blocked by the local security policy.",
};

export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    // Prefer the server’s sentence; never show a bare error code to the user.
    const readable = error.message && error.message !== error.code && error.code !== "request_failed";
    return readable ? error.message : API_ERRORS[error.code] ?? "Something went wrong. Please try again.";
  }
  return "Something went wrong. Please try again.";
}

export function messageForCode(code: string | null | undefined, fallback?: string): string {
  return (code && API_ERRORS[code]) || fallback || "Something went wrong while answering.";
}
