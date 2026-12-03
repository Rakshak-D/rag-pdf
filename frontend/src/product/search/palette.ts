import { useSyncExternalStore } from "react";

/** Open/closed state of the command palette, shared by the shell, the sidebar and shortcuts. */
let state: { open: boolean; query: string; nonce: number } = { open: false, query: "", nonce: 0 };
const listeners = new Set<() => void>();

function emit(next: typeof state) {
  state = next;
  for (const listener of listeners) listener();
}

export function openPalette(query = ""): void {
  emit({ open: true, query, nonce: state.nonce + 1 });
}

export function closePalette(): void {
  if (state.open) emit({ ...state, open: false });
}

export function usePalette() {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener); }, () => state, () => state);
}
