/** Pending evidence must not outlive its document. */
import { useSyncExternalStore } from "react";
import { ApiError, api } from "../api/client";
import { draftDocumentIds, forgetDraftDocuments } from "../chat/drafts";
import { currentCollection, forgetCollectedDocuments } from "./store";

let gone: ReadonlySet<string> = new Set();
const listeners = new Set<() => void>();
const checking = new Set<string>();

/** Documents confirmed to be gone. Views holding their own pending evidence drop it when this changes. */
export function useRemovedDocuments(): ReadonlySet<string> {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener); }, () => gone, () => gone);
}

/** Check what pending evidence points at against the library. A list can be a moment out of date, so a
 *  document is only treated as removed once the server says it does not exist. `onRemoved` is told how
 *  many collected selections were dropped. */
export async function reconcileEvidence(library: ReadonlySet<string>, onRemoved: (collected: number) => void): Promise<void> {
  const suspects = [...new Set([...currentCollection().map((item) => item.document_id), ...draftDocumentIds()])]
    .filter((id) => !library.has(id) && !gone.has(id) && !checking.has(id));
  if (!suspects.length) return;
  for (const id of suspects) checking.add(id);
  const confirmed: string[] = [];
  await Promise.all(suspects.map(async (id) => {
    try { await api.document(id); }
    catch (error) { if (error instanceof ApiError && error.status === 404) confirmed.push(id); }
    finally { checking.delete(id); }
  }));
  if (!confirmed.length) return;
  const removed = new Set(confirmed);
  gone = new Set([...gone, ...confirmed]);
  const collected = forgetCollectedDocuments(removed);
  forgetDraftDocuments(removed);
  for (const listener of listeners) listener();
  onRemoved(collected);
}

/** A document the library list shows again (the same file added back) is no longer treated as removed. */
export function documentsPresent(library: ReadonlySet<string>): void {
  if (![...gone].some((id) => library.has(id))) return;
  gone = new Set([...gone].filter((id) => !library.has(id)));
  for (const listener of listeners) listener();
}
