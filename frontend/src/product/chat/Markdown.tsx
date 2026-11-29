import { Fragment, type ReactNode } from "react";

interface MarkdownProps {
  text: string;
  /** Number of sources; markers outside 1..count render as plain text. */
  sourceCount: number;
  onCitation?: (n: number) => void;
  citedLabel?: (n: number) => string;
}

type Block =
  | { kind: "paragraph"; text: string }
  | { kind: "heading"; level: number; text: string }
  | { kind: "list"; ordered: boolean; start: number; items: string[] }
  | { kind: "code"; text: string }
  | { kind: "quote"; text: string }
  | { kind: "table"; header: string[]; rows: string[][] };

const LIST_ITEM = /^\s*(?:([-*+•])|(\d{1,3})[.)])\s+(.*)$/;

function splitRow(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
}

export function parseBlocks(source: string): Block[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: "paragraph", text: paragraph.join("\n") });
    paragraph = [];
  };
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i] ?? "";
    if (/^\s*```/.test(line)) {
      flush();
      const code: string[] = [];
      i += 1;
      while (i < lines.length && !/^\s*```/.test(lines[i] ?? "")) { code.push(lines[i] ?? ""); i += 1; }
      blocks.push({ kind: "code", text: code.join("\n") });
      continue;
    }
    if (!line.trim()) { flush(); continue; }
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) { flush(); blocks.push({ kind: "heading", level: heading[1]?.length ?? 2, text: heading[2] ?? "" }); continue; }
    if (/^\s*>/.test(line)) {
      flush();
      const quote: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i] ?? "")) { quote.push((lines[i] ?? "").replace(/^\s*>\s?/, "")); i += 1; }
      i -= 1;
      blocks.push({ kind: "quote", text: quote.join("\n") });
      continue;
    }
    const next = lines[i + 1] ?? "";
    if (line.includes("|") && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(next)) {
      flush();
      const header = splitRow(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && (lines[i] ?? "").includes("|") && (lines[i] ?? "").trim()) { rows.push(splitRow(lines[i] ?? "")); i += 1; }
      i -= 1;
      blocks.push({ kind: "table", header, rows });
      continue;
    }
    const item = LIST_ITEM.exec(line);
    if (item) {
      flush();
      const ordered = item[2] !== undefined;
      const items: string[] = [item[3] ?? ""];
      const start = ordered ? Number(item[2]) : 1;
      while (i + 1 < lines.length) {
        const following = lines[i + 1] ?? "";
        const match = LIST_ITEM.exec(following);
        if (match && (match[2] !== undefined) === ordered) { items.push(match[3] ?? ""); i += 1; }
        else if (following.trim() && /^\s{2,}/.test(following) && !match) { items[items.length - 1] += ` ${following.trim()}`; i += 1; }
        else break;
      }
      blocks.push({ kind: "list", ordered, start, items });
      continue;
    }
    paragraph.push(line);
  }
  flush();
  return blocks;
}

const INLINE = /(\[\d{1,2}\])|(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(__[^_\n]+__)|(\*[^*\s][^*\n]*\*)|(\[[^\]\n]+\]\(https?:\/\/[^)\s]+\))/g;

function inline(text: string, props: MarkdownProps, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let index = 0;
  for (const match of text.matchAll(INLINE)) {
    const at = match.index ?? 0;
    if (at > last) nodes.push(text.slice(last, at));
    const token = match[0];
    const key = `${keyPrefix}-${index++}`;
    if (match[1]) {
      const n = Number(token.slice(1, -1));
      if (n >= 1 && n <= props.sourceCount && props.onCitation) {
        nodes.push(
          <button key={key} type="button" className="citation" onClick={() => props.onCitation?.(n)}
            aria-label={props.citedLabel ? props.citedLabel(n) : `Source ${n}`}>{n}</button>,
        );
      } else if (n >= 1 && n <= props.sourceCount) {
        nodes.push(<span key={key} className="citation citation--static">{n}</span>);
      }
      // Markers that point at no source are dropped instead of shown as broken links.
    } else if (match[2]) nodes.push(<code key={key}>{token.slice(1, -1)}</code>);
    else if (match[3] || match[4]) nodes.push(<strong key={key}>{inline(token.slice(2, -2), props, key)}</strong>);
    else if (match[5]) nodes.push(<em key={key}>{inline(token.slice(1, -1), props, key)}</em>);
    else if (match[6]) {
      const split = token.indexOf("](");
      const label = token.slice(1, split);
      const href = token.slice(split + 2, -1);
      nodes.push(<a key={key} href={href} target="_blank" rel="noreferrer noopener">{label}</a>);
    }
    last = at + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function withBreaks(text: string, props: MarkdownProps, key: string): ReactNode[] {
  return text.split("\n").flatMap((line, index) => (index ? [<br key={`${key}-br-${index}`} />] : []).concat(
    <Fragment key={`${key}-l-${index}`}>{inline(line, props, `${key}-${index}`)}</Fragment>));
}

export function Markdown(props: MarkdownProps) {
  const blocks = parseBlocks(props.text);
  return (
    <div className="prose">
      {blocks.map((block, index) => {
        const key = `b${index}`;
        switch (block.kind) {
          case "heading": {
            const Tag = block.level <= 2 ? "h3" : "h4";
            return <Tag key={key}>{inline(block.text, props, key)}</Tag>;
          }
          case "list": {
            const items = block.items.map((item, itemIndex) => <li key={`${key}-${itemIndex}`}>{inline(item, props, `${key}-${itemIndex}`)}</li>);
            return block.ordered ? <ol key={key} start={block.start}>{items}</ol> : <ul key={key}>{items}</ul>;
          }
          case "code":
            return <pre key={key}><code>{block.text}</code></pre>;
          case "quote":
            return <blockquote key={key}>{withBreaks(block.text, props, key)}</blockquote>;
          case "table":
            return (
              <div key={key} className="prose__table">
                <table>
                  <thead><tr>{block.header.map((cell, cellIndex) => <th key={cellIndex}>{inline(cell, props, `${key}-h${cellIndex}`)}</th>)}</tr></thead>
                  <tbody>{block.rows.map((row, rowIndex) => (
                    <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{inline(cell, props, `${key}-${rowIndex}-${cellIndex}`)}</td>)}</tr>
                  ))}</tbody>
                </table>
              </div>
            );
          default:
            return <p key={key}>{withBreaks(block.text, props, key)}</p>;
        }
      })}
    </div>
  );
}
