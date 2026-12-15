import { hosted } from "../engine";
import { useSyncExternalStore } from "react";
import type { Quote } from "../api/types";
import { sameSelection } from "./asked";

export { asAsked, itemsOf } from "./asked";

/** Evidence being gathered: passages and pictures from any page of any document, in the order chosen.
 *  It lasts for the browser tab. The limits match the server's, which checks them again. */
export const MAX_ITEMS = 12;
export const MAX_IMAGES = 6;
export const MAX_TEXT_CHARS = 12_000;

export interface Collected extends Quote {
  key: string;
  /** The document's title when it was collected, for the list. */
  title: string;
}

const STORAGE = "rag-pdf.collection";
const listeners = new Set<() => void>();

function restore(): Collected[] {
  try {
    const value: unknown = JSON.parse(window.sessionStorage.getItem(STORAGE) ?? "[]");
    return Array.isArray(value) ? (value as Collected[]).filter((item) => item && typeof item.key === "string"
      && typeof item.document_id === "string" && Array.isArray(item.rects)).slice(0, MAX_ITEMS) : [];
  } catch { return []; }
}

let items: Collected[] = hosted ? [] : restore();

function commit(next: Collected[]): void {
  items = next;
  try { if (!hosted) window.sessionStorage.setItem(STORAGE, JSON.stringify(next)); } catch { /* kept in memory only */ }
  for (const listener of listeners) listener();
}

export function useCollection(): Collected[] {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener); }, () => items, () => items);
}


/** The collected item that is this same selection, if there is one. */
export function findCollected(quote: Quote, list: Collected[] = items): Collected | undefined {
  return list.find((item) => sameSelection(item, quote));
}

/** Fill in what the document says about an item (a picture's caption) once it has been read. */
export function describeCollected(key: string, text: string, rects?: number[][]): void {
  if (items.some((item) => item.key === key)) commit(items.map((item) => (item.key === key ? { ...item, text, ...(rects ? { rects } : {}) } : item)));
}

/** Add a selection. Returns why it was not added, or null. */
export function collect(quote: Quote, title: string): string | null {
  if (items.some((item) => sameSelection(item, quote))) return "That selection is already collected.";
  if (items.length >= MAX_ITEMS) return `A question can use up to ${MAX_ITEMS} selections. Remove one to add another.`;
  if (quote.kind === "figure" && items.filter((item) => item.kind === "figure").length >= MAX_IMAGES) {
    return `A question can use up to ${MAX_IMAGES} pictures. Remove one to add another.`;
  }
  if (quote.kind !== "figure" && items.reduce((total, item) => total + (item.kind === "figure" ? 0 : item.text.length), quote.text.length) > MAX_TEXT_CHARS) {
    return "The collected passages would be too long for one question. Remove one or select less text.";
  }
  const key = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  commit([...items, { ...quote, key, title }]);
  return null;
}

export function uncollect(key: string): void { commit(items.filter((item) => item.key !== key)); }
export function clearCollection(): void { if (items.length) commit([]); }
export function currentCollection(): Collected[] { return items; }

/** Drop what was collected from documents that are no longer in the library. Returns how many. */
export function forgetCollectedDocuments(gone: ReadonlySet<string>): number {
  const left = items.filter((item) => !gone.has(item.document_id));
  const removed = items.length - left.length;
  if (removed) commit(left);
  return removed;
}
