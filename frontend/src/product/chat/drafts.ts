import { mergeAsked, withoutDocuments } from "../collect/asked";
import type { Asked } from "../api/types";

/** Unsent text per conversation (or per new-chat surface), kept for this browser session only. */
export interface Draft {
  text: string;
  documents: string[];
  quote: Asked | null;
}

const drafts = new Map<string, Draft>();
const EMPTY: Draft = { text: "", documents: [], quote: null };

export function getDraft(key: string): Draft {
  return drafts.get(key) ?? EMPTY;
}

export function setDraft(key: string, change: Partial<Draft>): void {
  const next = { ...getDraft(key), ...change };
  if (!next.text && !next.documents.length && !next.quote) drafts.delete(key);
  else drafts.set(key, next);
}

/** A question that was not sent goes back where it was written. The view showing that
 *  conversation may be a new instance by then, so it is told through an event. */
export const RESTORE_DRAFT = "rag-pdf:restore-draft";
export interface Restore {
  key: string;
  text: string;
  quote: Asked | null;
  /** Where the attachment is held, when that is not with the text (the reader holds its own). */
  quoteKey?: string;
  /** The stored question this text was an edit of, so sending it again is still an edit. */
  edit?: string;
}

/** What was already in the box is never replaced: the returned question goes in front of it. */
export function mergeText(current: string, returned: string): string {
  if (!current.trim()) return returned;
  if (!returned.trim() || current.includes(returned)) return current;
  return `${returned}\n\n${current}`;
}

export function restoreDraft(detail: Restore): void {
  setDraft(detail.key, { text: mergeText(getDraft(detail.key).text, detail.text) });
  if (detail.quote) {
    const holder = detail.quoteKey ?? detail.key;
    setDraft(holder, { quote: mergeAsked(getDraft(holder).quote, detail.quote) });
  }
  window.dispatchEvent(new CustomEvent<Restore>(RESTORE_DRAFT, { detail }));
}

export function clearDraft(key: string): void {
  drafts.delete(key);
}

/** The documents any unsent draft points at. */
export function draftDocumentIds(): string[] {
  return [...drafts.values()].flatMap((draft) => [...draft.documents,
    ...(draft.quote ? (draft.quote.kind === "set" ? draft.quote.items : [draft.quote]).map((item) => item.document_id) : [])]);
}

/** Take removed documents out of every draft; what is left of each draft stays. */
export function forgetDraftDocuments(gone: ReadonlySet<string>): void {
  for (const [key, draft] of [...drafts]) {
    setDraft(key, { documents: draft.documents.filter((id) => !gone.has(id)), quote: withoutDocuments(draft.quote, gone) });
  }
}
