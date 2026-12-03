import type { ReactNode } from "react";

function escape(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** A window of `text` around the first matched term. */
export function snippet(text: string, terms: string[], width = 220): string {
  const flat = text.replace(/\s+/g, " ").trim();
  const lowered = flat.toLowerCase();
  const positions = terms.map((term) => lowered.indexOf(term.toLowerCase())).filter((position) => position >= 0);
  if (!positions.length || flat.length <= width) return flat.length <= width ? flat : `${flat.slice(0, width)}…`;
  const start = Math.max(0, Math.min(...positions) - Math.round(width / 3));
  const piece = flat.slice(start, start + width);
  return `${start > 0 ? "…" : ""}${piece}${start + width < flat.length ? "…" : ""}`;
}

/** Mark words that start with one of the search terms. */
export function highlight(text: string, terms: string[]): ReactNode {
  const usable = terms.filter((term) => term.length > 1 || /\d/.test(term));
  if (!usable.length) return text;
  const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(${usable.map(escape).join("|")})`, "giu");
  const parts: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    const index = match.index;
    if (index > last) parts.push(text.slice(last, index));
    // Extend the mark to the end of the word, so "launch" marks "launched".
    const rest = text.slice(index).match(/^[\p{L}\p{N}]+/u)?.[0] ?? match[0];
    parts.push(<mark key={index}>{rest}</mark>);
    last = index + rest.length;
    pattern.lastIndex = last;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}
