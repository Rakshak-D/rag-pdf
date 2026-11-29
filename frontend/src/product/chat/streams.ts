import { useSyncExternalStore } from "react";
import { ApiError, api, isAbort } from "../api/client";
import type { AnswerEvent, Message, Notice, Source } from "../api/types";

export interface LiveAnswer {
  conversationId: string;
  question: string;
  userMessageId: string | null;
  messageId: string | null;
  content: string;
  mode: "general" | "documents" | null;
  model: string | null;
  sources: Source[];
  notices: Notice[];
  phase: "sending" | "thinking" | "writing" | "done" | "stopped" | "failed";
  final: Message | null;
  error: { code: string; message: string } | null;
  controller: AbortController;
}

type Listener = () => void;
const answers = new Map<string, LiveAnswer>();
const listeners = new Set<Listener>();
let snapshot: ReadonlyMap<string, LiveAnswer> = new Map();

function emit(): void {
  snapshot = new Map(answers);
  for (const listener of listeners) listener();
}

function update(conversationId: string, change: Partial<LiveAnswer>): void {
  const current = answers.get(conversationId);
  if (!current) return;
  answers.set(conversationId, { ...current, ...change });
  emit();
}

function subscribe(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useLiveAnswers(): ReadonlyMap<string, LiveAnswer> {
  return useSyncExternalStore(subscribe, () => snapshot, () => snapshot);
}

export function isAnswering(conversationId: string): boolean {
  const live = answers.get(conversationId);
  return live !== undefined && ["sending", "thinking", "writing"].includes(live.phase);
}

export function clearAnswer(conversationId: string): void {
  if (answers.delete(conversationId)) emit();
}

export function stopAnswer(conversationId: string): void {
  const live = answers.get(conversationId);
  if (live && ["sending", "thinking", "writing"].includes(live.phase)) live.controller.abort();
}

/** Ask a question (or retry the last one) and stream the answer into the store. */
export async function startAnswer(conversationId: string, question: string, options: { retry?: boolean; onSettled?: () => void } = {}): Promise<void> {
  const controller = new AbortController();
  answers.set(conversationId, {
    conversationId, question, userMessageId: null, messageId: null, content: "", mode: null, model: null,
    sources: [], notices: [], phase: "sending", final: null, error: null, controller,
  });
  emit();
  try {
    const events = options.retry ? api.retry(conversationId, controller.signal) : api.ask(conversationId, question, controller.signal);
    for await (const event of events as AsyncGenerator<AnswerEvent>) {
      switch (event.type) {
        case "accepted":
          update(conversationId, { userMessageId: event.user_message_id, messageId: event.message_id, phase: "thinking" });
          break;
        case "start":
          update(conversationId, { mode: event.mode, model: event.model, sources: event.sources, notices: event.notices, phase: "thinking" });
          break;
        case "delta": {
          const current = answers.get(conversationId);
          if (current) update(conversationId, { content: current.content + event.text, phase: "writing" });
          break;
        }
        case "done":
          update(conversationId, { final: event.message, phase: "done" });
          break;
        case "error":
          update(conversationId, { final: event.message_record ?? null, error: { code: event.code, message: event.message }, phase: "failed" });
          break;
      }
    }
    const current = answers.get(conversationId);
    if (current && !["done", "failed"].includes(current.phase)) {
      update(conversationId, { phase: "failed", error: { code: "stream_interrupted", message: "The answer was interrupted." } });
    }
  } catch (error) {
    if (isAbort(error)) update(conversationId, { phase: "stopped" });
    else if (error instanceof ApiError) update(conversationId, { phase: "failed", error: { code: error.code, message: error.message } });
    else update(conversationId, { phase: "failed", error: { code: "stream_interrupted", message: "The connection to RAG-PDF was lost." } });
  } finally {
    options.onSettled?.();
  }
}
