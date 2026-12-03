import { useSyncExternalStore } from "react";
import { VISION_CHANGED } from "../viewer/useVision";
import { ApiError, api, isAbort } from "../api/client";
import type { AnswerEvent, Asked, Message, Notice, Source, ThinkingChoice } from "../api/types";

export interface LiveAnswer {
  conversationId: string;
  question: string;
  quote: Asked | null;
  /** The stored question being replaced (edit) or regenerated (retry); hidden while live. */
  replacing: string | null;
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
  startedAt: number;
  /** A vision model being tested before it is given a figure. */
  checking?: string | null;
  /** Work done before the answer starts, in words ("Looking at figure 2 of 3"). */
  activity?: string | null;
  /** Reasoning streamed by a model that is thinking, and when it started. */
  thought: string;
  thinkingSince: number | null;
  thoughtMs: number | null;
}

type Listener = () => void;
const answers = new Map<string, LiveAnswer>();
const listeners = new Set<Listener>();
let snapshot: ReadonlyMap<string, LiveAnswer> = new Map();

function emit(): void {
  snapshot = new Map(answers);
  for (const listener of listeners) listener();
}

/** Change the live answer only if it is still the one this stream started (a newer question replaces it). */
function update(conversationId: string, controller: AbortController, change: Partial<LiveAnswer>): void {
  const current = answers.get(conversationId);
  if (!current || current.controller !== controller) return;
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

/* Titles written after an answer: the sidebar and the conversation header listen. */
type TitleListener = (conversationId: string, title: string) => void;
const titleListeners = new Set<TitleListener>();
export function onTitle(listener: TitleListener): () => void {
  titleListeners.add(listener);
  return () => titleListeners.delete(listener);
}
/** Recently renamed conversations, so the new title can be animated once where it appears. */
const freshTitles = new Map<string, number>();
export function isFreshTitle(conversationId: string): boolean {
  const at = freshTitles.get(conversationId);
  return at !== undefined && Date.now() - at < 4000;
}
function announceTitle(conversationId: string, title: string): void {
  freshTitles.set(conversationId, Date.now());
  for (const listener of titleListeners) listener(conversationId, title);
}

/** Ask a question (or retry the last one) and stream the answer into the store. */
export interface AnswerOptions {
  retry?: boolean;
  /** Replace this stored question (and everything after it) with `question`. */
  edit?: string;
  quote?: Asked | null;
  thinking?: ThinkingChoice | null;
  /** The stored question the live exchange replaces, so it is hidden meanwhile. */
  replacing?: string | null;
  onSettled?: () => void;
  /** The question is stored (and the conversation has its first title). */
  onAccepted?: () => void;
  /** The request failed before the question was stored: what was typed and attached should come back. */
  onRejected?: (message: string) => void;
}

export async function startAnswer(conversationId: string, question: string, options: AnswerOptions = {}): Promise<void> {
  if (isAnswering(conversationId)) return;
  const controller = new AbortController();
  answers.set(conversationId, {
    conversationId, question, quote: options.quote ?? null, replacing: options.replacing ?? null,
    userMessageId: null, messageId: null, content: "", mode: null, model: null,
    sources: [], notices: [], phase: "sending", final: null, error: null, controller, startedAt: Date.now(),
    thought: "", thinkingSince: null, thoughtMs: null,
  });
  emit();
  let settled = false;
  let accepted = false;
  const settle = () => { if (!settled) { settled = true; window.dispatchEvent(new Event(VISION_CHANGED)); options.onSettled?.(); } };
  // Tokens arrive far faster than anyone reads; render them at most every 40 ms so the
  // interface stays out of the way of the model running on the same machine.
  let pending = "";
  let pendingThought = "";
  let flushTimer = 0;
  const flush = () => {
    window.clearTimeout(flushTimer);
    flushTimer = 0;
    const current = answers.get(conversationId);
    const text = pending;
    const thought = pendingThought;
    pending = "";
    pendingThought = "";
    if (!current || current.controller !== controller) return;
    if (thought) update(conversationId, controller, { thought: current.thought + thought, thinkingSince: current.thinkingSince ?? Date.now() });
    if (text) {
      const now = answers.get(conversationId) ?? current;
      update(conversationId, controller, { content: now.content + text, phase: "writing",
        thoughtMs: now.thoughtMs ?? (now.thinkingSince ? Date.now() - now.thinkingSince : null) });
    }
  };
  try {
    const events = options.retry ? api.retry(conversationId, controller.signal)
      : options.edit ? api.edit(conversationId, options.edit, question, controller.signal)
        : api.ask(conversationId, question, controller.signal, options.quote ?? null, options.thinking ?? null);
    for await (const event of events as AsyncGenerator<AnswerEvent>) {
      switch (event.type) {
        case "accepted":
          accepted = true;
          update(conversationId, controller, { userMessageId: event.user_message_id, messageId: event.message_id, phase: "thinking" });
          options.onAccepted?.();
          break;
        case "status":
          update(conversationId, controller, event.stage === "checking_vision" ? { checking: event.model, activity: null, phase: "thinking" }
            : { checking: null, phase: "thinking",
              activity: event.stage === "finding_figures" ? "Finding figures in your documents" : `Looking at figure ${event.step} of ${event.steps}` });
          break;
        case "start":
          update(conversationId, controller, { mode: event.mode, model: event.model, sources: event.sources, notices: event.notices, phase: "thinking", checking: null, activity: null });
          break;
        case "thinking":
          pendingThought += event.text;
          if (!flushTimer) flushTimer = window.setTimeout(flush, 80);
          break;
        case "delta":
          pending += event.text;
          if (!flushTimer) flushTimer = window.setTimeout(flush, 40);
          break;
        case "done":
          flush();
          update(conversationId, controller, { final: event.message, phase: "done" });
          // The answer is complete; the stream may stay open a moment longer for the title.
          settle();
          break;
        case "error":
          flush();
          update(conversationId, controller, { final: event.message_record ?? null, error: { code: event.code, message: event.message }, phase: "failed" });
          break;
        case "title":
          announceTitle(event.conversation_id, event.title);
          break;
      }
    }
    flush();
    const current = answers.get(conversationId);
    if (current && current.controller === controller && !["done", "failed"].includes(current.phase)) {
      update(conversationId, controller, { phase: "failed", error: { code: "stream_interrupted", message: "The answer was interrupted." } });
    }
  } catch (error) {
    flush();
    if (!accepted && !isAbort(error)) options.onRejected?.(error instanceof ApiError ? error.message : "The connection to RAG-PDF was lost.");
    const current = answers.get(conversationId);
    const finished = current?.controller !== controller || current.phase === "done";
    if (finished) {
      // The answer was already complete (only the title was still to come): nothing to report.
    } else if (isAbort(error)) update(conversationId, controller, { phase: "stopped" });
    else if (error instanceof ApiError) update(conversationId, controller, { phase: "failed", error: { code: error.code, message: error.message } });
    else update(conversationId, controller, { phase: "failed", error: { code: "stream_interrupted", message: "The connection to RAG-PDF was lost." } });
  } finally {
    settle();
  }
}
