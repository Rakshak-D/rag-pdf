import type { ReactNode } from "react";

const WORD = /[\p{L}\p{N}]+/gu;
const STOP = new Set("a an and are as at be by for from has have in is it its of on or that the this to was were with".split(" "));
// A full stop after these is not the end of a sentence ("Nov. 26", "Dr. Ortiz", "U.S. Department").
const ABBREVIATIONS = /(?:\b(?:jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|dr|mr|mrs|ms|prof|st|no|vol|fig|eq|approx|vs|etc|inc|ltd|co|e\.g|i\.e)|\b[A-Z](?:\.[A-Z])*)\.$/i;

function tokens(text: string): string[] {
  return (text.toLowerCase().match(WORD) ?? []).filter((token) => !STOP.has(token) && (token.length > 2 || /\d/.test(token)));
}

/** Split a passage into sentences without breaking at abbreviations or initials. */
export function sentences(passage: string): string[] {
  const pieces = passage.split(/(?<=[.!?]["”’)]?)(\s+)(?=["“(]?[A-Z0-9])/);
  const result: string[] = [];
  for (let index = 0; index < pieces.length; index += 2) {
    const text = pieces[index] ?? "";
    const space = pieces[index + 1] ?? "";
    const last = result.length - 1;
    if (last >= 0 && ABBREVIATIONS.test((result[last] ?? "").trimEnd())) result[last] += text + space;
    else result.push(text + space);
  }
  return result.filter((sentence) => sentence.length > 0);
}

function best(parts: string[], value: string): number {
  const wanted = new Set(tokens(value));
  if (!wanted.size) return -1;
  let index = -1;
  let score = 0;
  parts.forEach((sentence, position) => {
    const have = new Set(tokens(sentence));
    let hits = 0;
    for (const token of wanted) if (have.has(token)) hits += 1;
    if (hits > score) { score = hits; index = position; }
  });
  return index >= 0 && score / wanted.size >= 0.34 ? index : -1;
}

/** The sentence of a passage that carries a value, marked, so evidence can be checked at a glance.
 *  With `focus`, only that sentence is returned (elided on either side). Returns the passage unchanged
 *  when no sentence shares enough of the value's words. */
export function markEvidence(passage: string, value: string, focus = false): ReactNode {
  const parts = sentences(passage);
  const found = best(parts, value);
  if (found < 0) return passage;
  if (focus) {
    return <>{found > 0 ? "… " : ""}<mark className="evidence-mark">{parts[found]?.trim()}</mark>{found < parts.length - 1 ? " …" : ""}</>;
  }
  return parts.map((sentence, index) => (index === found ? <mark key={index} className="evidence-mark">{sentence}</mark> : sentence));
}
