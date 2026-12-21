/**
 * Where reading was left off. A small preference kept on this device so Home can offer to continue;
 * it holds a document id and a page number, nothing from the document itself.
 */
const KEY = "rag-pdf.reading";

export interface ReadingPlace { id: string; page: number; at: number }

export function rememberReading(id: string, page: number): void {
  try { window.localStorage.setItem(KEY, JSON.stringify({ id, page, at: Date.now() } satisfies ReadingPlace)); } catch { /* a convenience only */ }
}

export function lastReading(): ReadingPlace | null {
  try {
    const value = JSON.parse(window.localStorage.getItem(KEY) ?? "null") as Partial<ReadingPlace> | null;
    return value && typeof value.id === "string" && Number.isInteger(value.page) && (value.page ?? 0) > 0
      ? { id: value.id, page: value.page as number, at: Number(value.at) || 0 } : null;
  } catch { return null; }
}
