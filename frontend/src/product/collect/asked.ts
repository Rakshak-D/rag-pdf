/** What a question is about: one selection or several. Pure operations on that value. */
import type { Asked, Quote } from "../api/types";
import { sameRegion } from "../viewer/regions";

export const sameSelection = (a: Quote, b: Quote) => a.document_id === b.document_id && a.kind === b.kind && (a.kind === "figure"
  ? sameRegion({ page: a.page, rect: a.rects[0] ?? [], shape: a.shape }, { page: b.page, rect: b.rects[0] ?? [], shape: b.shape })
  : a.page === b.page && a.text === b.text);

/** What a question about these selections sends: one selection as itself, several as a set. */
export function asAsked(selections: Quote[]): Asked | null {
  const plain = selections.map(({ document_id, page, text, rects, kind, shape }) =>
    ({ document_id, page, text, rects, ...(kind ? { kind } : {}), ...(shape ? { shape } : {}) }));
  if (!plain.length) return null;
  return plain.length === 1 ? plain[0] as Quote : { kind: "set", items: plain };
}

/** The selections of a question, one or many. */
export function itemsOf(asked: Asked): Quote[] {
  return asked.kind === "set" ? asked.items : [asked];
}

/** Both sets of selections, each listed once, in the order given. */
export function mergeAsked(first: Asked | null, second: Asked | null): Asked | null {
  const merged: Quote[] = [];
  for (const item of [...(first ? itemsOf(first) : []), ...(second ? itemsOf(second) : [])]) {
    if (!merged.some((other) => sameSelection(other, item))) merged.push(item);
  }
  return asAsked(merged);
}

/** `asked` without the selections in `sent`; the same value if none of them were in it. */
export function withoutSelections(asked: Asked | null, sent: Asked | null): Asked | null {
  if (!asked || !sent) return asked;
  const gone = itemsOf(sent);
  const left = itemsOf(asked).filter((item) => !gone.some((other) => sameSelection(other, item)));
  return left.length === itemsOf(asked).length ? asked : asAsked(left);
}

/** `asked` without anything from these documents; the same value if there was nothing. */
export function withoutDocuments(asked: Asked | null, documents: ReadonlySet<string>): Asked | null {
  if (!asked) return asked;
  const left = itemsOf(asked).filter((item) => !documents.has(item.document_id));
  return left.length === itemsOf(asked).length ? asked : asAsked(left);
}
