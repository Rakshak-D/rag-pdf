import { Fragment, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Icon } from "../ui/Icon";
import { Popover } from "../ui/Popover";
import { rememberOrigin } from "./flight";
import { Tex } from "./MathView";
import { highlight } from "./syntax";
import { texToText } from "./mathParse";
import { TechFrame } from "./TechFrame";

interface MarkdownProps {
  text: string;
  /** Number of sources; markers outside 1..count render as plain text. */
  sourceCount: number;
  onCitation?: (n: number) => void;
  citedLabel?: (n: number) => string;
  /** The passage behind a citation, shown when the pointer rests on it. */
  preview?: (n: number) => { title: string; page: number; text: string } | null;
  /** Shown under the first block that cites any of these numbers (a figure beside the words about it). */
  attach?: { numbers: number[]; anchors?: Record<number, number[]>; render: (numbers: number[]) => ReactNode };
}

interface ListItem { text: string; children: Block[] }

type Block =
  | { kind: "paragraph"; text: string }
  | { kind: "heading"; level: number; text: string }
  | { kind: "list"; ordered: boolean; start: number; items: ListItem[] }
  | { kind: "code"; text: string; language: string; open: boolean }
  | { kind: "quote"; text: string }
  | { kind: "math"; text: string; open: boolean }
  | { kind: "table"; header: string[]; rows: string[][] };

function listText(items: ListItem[]): string {
  return items.map((item) => [item.text, ...item.children.map(textOf)].join("\n")).join("\n");
}
function textOf(block: Block): string {
  if (block.kind === "list") return listText(block.items);
  if (block.kind === "table") return [block.header, ...block.rows].map((row) => row.join(" ")).join("\n");
  return block.text;
}

/** For each block, which of the numbers belong after it: cited there for the first time, or (with
 *  ``anchors``) the first block citing one of the passages a picture shares its page with. */
export function placeAfter(text: string, numbers: number[], anchors: Record<number, number[]> = {}): number[][] {
  const left = new Set(numbers);
  return parseBlocks(text).map((block) => {
    if (block.kind === "code" || block.kind === "heading" || block.kind === "math") return [];
    const found: number[] = [];
    for (const match of textOf(block).matchAll(/\[(\d{1,2})\]/g)) {
      const cited = Number(match[1]);
      if (left.delete(cited)) found.push(cited);
      for (const waiting of [...left]) {
        if (anchors[waiting]?.includes(cited)) { left.delete(waiting); found.push(waiting); }
      }
    }
    return found;
  });
}

/** A citation: opens its passage on click, and previews it when the pointer rests on it. */
function Citation({ n, label, preview, onOpen }: { n: number; label: string; preview: { title: string; page: number; text: string } | null; onOpen: () => void }) {
  const ref = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const previewId = useId();
  const timer = useRef(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const show = () => { window.clearTimeout(timer.current); timer.current = window.setTimeout(() => setOpen(true), 260); };
  const hide = () => { window.clearTimeout(timer.current); setOpen(false); };
  const leave = () => {
    window.clearTimeout(timer.current);
    if (!ref.current?.matches(":focus-visible")) timer.current = window.setTimeout(hide, 130);
  };
  return (
    <>
      <button ref={ref} type="button" className="citation" data-cite={n} onClick={(event) => { rememberOrigin(event.currentTarget, n); hide(); onOpen(); }} aria-label={label}
        aria-describedby={preview && open ? previewId : undefined}
        onFocus={event => { if (preview && event.currentTarget.matches(":focus-visible")) setOpen(true); }}
        onBlur={hide} onMouseEnter={preview ? show : undefined} onMouseLeave={preview ? leave : undefined}>{n}</button>
      {preview ? (
        <Popover anchor={ref} open={open} onClose={hide} placement="above" align="center" className="cite-card"
          surface={{ id: previewId, role: "tooltip", onMouseEnter: () => window.clearTimeout(timer.current), onMouseLeave: leave }}>
          <span className="cite-card__meta"><span className="cite-card__n">{n}</span>{preview.title} · p. {preview.page}</span>
          <span className="cite-card__text">{preview.text.length > 320 ? `${preview.text.slice(0, 320).trimEnd()}…` : preview.text}</span>
        </Popover>
      ) : null}
    </>
  );
}

const LIST_ITEM = /^(\s*)(?:([-*+•])|(\d{1,3})[.)])\s+(.*)$/;
const MATH_ENV = /^\s*\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|[pbBvV]?matrix|cases|array)\}/;

function splitRow(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
}

function indentOf(line: string): number {
  const lead = /^[ \t]*/.exec(line)?.[0] ?? "";
  return lead.replace(/\t/g, "    ").length;
}

/** The run of list lines starting at ``start``, folded into nested items by indentation. */
function readList(lines: string[], start: number): { block: Block; next: number } {
  type Flat = { indent: number; ordered: boolean; start: number; text: string };
  const flat: Flat[] = [];
  let i = start;
  while (i < lines.length) {
    const line = lines[i] ?? "";
    if (!line.trim()) {
      let ahead = i + 1;
      while (ahead < lines.length && !(lines[ahead] ?? "").trim()) ahead += 1;
      const following = lines[ahead] ?? "";
      if (ahead < lines.length && ahead - i <= 2 && (LIST_ITEM.test(following) || (indentOf(following) >= 2 && flat.length))) { i = ahead; continue; }
      break;
    }
    const match = LIST_ITEM.exec(line);
    if (match) {
      flat.push({ indent: (match[1] ?? "").replace(/\t/g, "    ").length, ordered: match[3] !== undefined, start: match[3] !== undefined ? Number(match[3]) : 1, text: match[4] ?? "" });
      i += 1;
      continue;
    }
    if (flat.length && indentOf(line) >= 2 && !/^\s*(```|\$\$|>|#{1,4}\s)/.test(line)) {
      (flat[flat.length - 1] as Flat).text += ` ${line.trim()}`;
      i += 1;
      continue;
    }
    break;
  }
  const root: Extract<Block, { kind: "list" }> = { kind: "list", ordered: flat[0]?.ordered ?? false, start: flat[0]?.start ?? 1, items: [] };
  const stack: Array<{ indent: number; list: Extract<Block, { kind: "list" }> }> = [{ indent: flat[0]?.indent ?? 0, list: root }];
  for (const item of flat) {
    while (stack.length > 1 && item.indent < (stack[stack.length - 1] as { indent: number }).indent) stack.pop();
    let top = stack[stack.length - 1] as { indent: number; list: Extract<Block, { kind: "list" }> };
    if (item.indent > top.indent && top.list.items.length) {
      const parent = top.list.items[top.list.items.length - 1] as ListItem;
      const child: Extract<Block, { kind: "list" }> = { kind: "list", ordered: item.ordered, start: item.start, items: [] };
      parent.children.push(child);
      stack.push({ indent: item.indent, list: child });
      top = stack[stack.length - 1] as typeof top;
    }
    top.list.items.push({ text: item.text, children: [] });
  }
  return { block: root, next: i };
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
    const fence = /^\s*```\s*([\w+#.-]*)/.exec(line);
    if (fence) {
      flush();
      const code: string[] = [];
      i += 1;
      while (i < lines.length && !/^\s*```/.test(lines[i] ?? "")) { code.push(lines[i] ?? ""); i += 1; }
      blocks.push({ kind: "code", text: code.join("\n"), language: fence[1] ?? "", open: i >= lines.length });
      continue;
    }
    const trimmed = line.trim();
    // Display mathematics on its own lines: $$ … $$, \[ … \] or a bare environment.
    const dollars = /^\$\$([\s\S]*)$/.exec(trimmed);
    const bracket = /^\\\[([\s\S]*)$/.exec(trimmed);
    const env = MATH_ENV.exec(line);
    if (dollars || bracket || env) {
      flush();
      const closer = dollars ? "$$" : bracket ? "\\]" : "";
      let body = dollars ? dollars[1] ?? "" : bracket ? bracket[1] ?? "" : line;
      const parts: string[] = [];
      let open = false;
      if (env) {
        const name = env[1] as string;
        let guard = i;
        parts.push(line);
        while (!new RegExp(`\\\\end\\{${name.replace("*", "\\*")}\\}`).test(lines[guard] ?? "") && guard + 1 < lines.length) { guard += 1; parts.push(lines[guard] ?? ""); }
        open = !new RegExp(`\\\\end\\{${name.replace("*", "\\*")}\\}`).test(lines[guard] ?? "");
        i = guard;
        blocks.push({ kind: "math", text: parts.join("\n"), open });
        continue;
      }
      const same = body.indexOf(closer);
      if (same >= 0) { blocks.push({ kind: "math", text: body.slice(0, same), open: false }); continue; }
      parts.push(body);
      let closed = false;
      while (i + 1 < lines.length) {
        i += 1;
        body = lines[i] ?? "";
        const end = body.indexOf(closer);
        if (end >= 0) { parts.push(body.slice(0, end)); closed = true; break; }
        parts.push(body);
      }
      blocks.push({ kind: "math", text: parts.join("\n").trim(), open: !closed });
      continue;
    }
    if (!trimmed) { flush(); continue; }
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
    if (LIST_ITEM.test(line)) {
      flush();
      const { block, next: after } = readList(lines, i);
      blocks.push(block);
      i = after - 1;
      continue;
    }
    paragraph.push(line);
  }
  flush();
  return blocks;
}

/* Inline: citations, code, mathematics, emphasis, links. Mathematics comes before emphasis so that
   asterisks and underscores inside a formula are not read as styling. */
const INLINE = new RegExp([
  String.raw`(?<cite>\[\d{1,2}\])`,
  String.raw`(?<code>` + "`[^`\\n]+`" + String.raw`)`,
  String.raw`(?<dd>\$\$[^$\n]+\$\$)`,
  String.raw`(?<paren>\\\([^\n]+?\\\))`,
  String.raw`(?<dollar>\$(?=[^\s$])(?:\\.|[^$\\\n])*?[^\s$\\]\$(?![0-9]))`,
  String.raw`(?<one>\$[^\s$\\]\$(?![0-9]))`,
  String.raw`(?<bold>\*\*[^*\n]+\*\*|__[^_\n]+__)`,
  String.raw`(?<em>\*[^*\s][^*\n]*\*)`,
  String.raw`(?<md>\[[^\]\n]+\]\(https?:\/\/[^)\s]+\))`,
  String.raw`(?<url>https?:\/\/[^\s<>()\[\]]*[^\s<>()\[\].,;:!?'"])`,
].join("|"), "g");

function inline(text: string, props: MarkdownProps, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let index = 0;
  for (const match of text.matchAll(INLINE)) {
    const at = match.index ?? 0;
    if (at > last) nodes.push(text.slice(last, at));
    const token = match[0];
    const found = match.groups ?? {};
    const key = `${keyPrefix}-${index++}`;
    if (found.cite) {
      const n = Number(token.slice(1, -1));
      if (n >= 1 && n <= props.sourceCount && props.onCitation) {
        nodes.push(
          <Citation key={key} n={n} label={props.citedLabel ? props.citedLabel(n) : `Source ${n}`} preview={props.preview?.(n) ?? null}
            onOpen={() => props.onCitation?.(n)} />,
        );
      } else if (n >= 1 && n <= props.sourceCount) {
        nodes.push(<span key={key} className="citation citation--static">{n}</span>);
      }
      // Markers that point at no source are dropped instead of shown as broken links.
    } else if (found.code) nodes.push(<code key={key}>{token.slice(1, -1)}</code>);
    else if (found.dd) nodes.push(<Tex key={key} source={token.slice(2, -2)} display />);
    else if (found.paren) nodes.push(<Tex key={key} source={token.slice(2, -2)} />);
    else if (found.dollar || found.one) nodes.push(<Tex key={key} source={token.slice(1, -1)} />);
    else if (found.bold) nodes.push(<strong key={key}>{inline(token.slice(2, -2), props, key)}</strong>);
    else if (found.em) nodes.push(<em key={key}>{inline(token.slice(1, -1), props, key)}</em>);
    else if (found.md) {
      const split = token.indexOf("](");
      nodes.push(<a key={key} href={token.slice(split + 2, -1)} target="_blank" rel="noreferrer noopener">{token.slice(1, split)}</a>);
    } else if (found.url) {
      nodes.push(<a key={key} href={token} target="_blank" rel="noreferrer noopener" className="prose__url">{token}</a>);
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

function CodeBlock({ text, language, open }: { text: string; language: string; open: boolean }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const tokens = highlight(text, language);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), 1400);
    } catch { setCopied(false); }
  };
  return (
    <figure className="code">
      <figcaption className="code__bar">
        <span className="code__lang">{language || "code"}</span>
        {open ? null : (
          <button type="button" className="code__copy" onClick={() => void copy()} aria-label={copied ? "Copied" : "Copy code"}>
            <Icon name={copied ? "check" : "copy"} size={13} />{copied ? "Copied" : "Copy"}
          </button>
        )}
      </figcaption>
      <pre tabIndex={0}><code>{tokens.map((token, i) => (token.kind === "plain" ? token.text : <span key={i} className={`tok tok--${token.kind}`}>{token.text}</span>))}</code></pre>
    </figure>
  );
}

/** Columns whose every body cell is a number (with an optional unit or percent sign) line up on the right. */
const NUMBER = /^[−+-]?\s*\d[\d,.\s]*(?:[eE][−+-]?\d+)?\s*(?:%|[a-zA-Zµμ]{1,4})?$/;
export function numericColumns(header: string[], rows: string[][]): boolean[] {
  return header.map((_, column) => rows.length > 0 && rows.every((row) => NUMBER.test((row[column] ?? "").trim())));
}

function ListView({ block, props, keyPrefix }: { block: Extract<Block, { kind: "list" }>; props: MarkdownProps; keyPrefix: string }) {
  const items = block.items.map((item, i) => (
    <li key={`${keyPrefix}-${i}`}>
      {inline(item.text, props, `${keyPrefix}-${i}`)}
      {item.children.map((child, c) => child.kind === "list" ? <ListView key={c} block={child} props={props} keyPrefix={`${keyPrefix}-${i}-${c}`} /> : null)}
    </li>
  ));
  return block.ordered ? <ol start={block.start}>{items}</ol> : <ul>{items}</ul>;
}

export function Markdown(props: MarkdownProps) {
  const blocks = parseBlocks(props.text);
  const placed = props.attach ? placeAfter(props.text, props.attach.numbers, props.attach.anchors) : [];
  const draw = (block: Block, index: number): ReactNode => {
    const key = `b${index}`;
    switch (block.kind) {
      case "heading": {
        const Tag = block.level <= 2 ? "h3" : "h4";
        return <Tag key={key}>{inline(block.text, props, key)}</Tag>;
      }
      case "list": return <ListView key={key} block={block} props={props} keyPrefix={key} />;
      case "code": return <CodeBlock key={key} text={block.text} language={block.language} open={block.open} />;
      case "math":
        return block.open
          // A formula still being written stays as its source until it closes, so the page does not jump.
          ? <pre key={key} className="prose__math prose__math--pending" aria-busy="true">{block.text}</pre>
          : (
            <TechFrame key={key} label="Equation" copyLabel="Copy LaTeX" copyText={block.text.trim()} className="tech--math">
              {() => <div className="prose__math" tabIndex={0} role="group" aria-label={texToText(block.text)}><Tex source={block.text} display /></div>}
            </TechFrame>
          );
      case "quote": return <blockquote key={key}>{withBreaks(block.text, props, key)}</blockquote>;
      case "table": {
        const numeric = numericColumns(block.header, block.rows);
        const align = (column: number) => (numeric[column] ? "num" : undefined);
        const text = [block.header, ...block.rows].map((row) => row.join("\t")).join("\n");
        return (
          <TechFrame key={key} label="Table" copyLabel="Copy table" copyText={text} className="tech--table">
            {(expanded) => (
              <div className={`prose__table${expanded ? " prose__table--expanded" : ""}`} tabIndex={0} role="region" aria-label="Table">
                <table>
                  <thead><tr>{block.header.map((cell, cellIndex) => <th key={cellIndex} scope="col" className={align(cellIndex)}>{inline(cell, props, `${key}-h${cellIndex}`)}</th>)}</tr></thead>
                  <tbody>{block.rows.map((row, rowIndex) => (
                    <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex} className={align(cellIndex)}>{inline(cell, props, `${key}-${rowIndex}-${cellIndex}`)}</td>)}</tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </TechFrame>
        );
      }
      default: return <p key={key}>{withBreaks(block.text, props, key)}</p>;
    }
  };
  return (
    <div className="prose">
      {blocks.map((block, index) => (
        <Fragment key={`f${index}`}>
          {draw(block, index)}
          {placed[index]?.length ? props.attach?.render(placed[index] ?? []) : null}
        </Fragment>
      ))}
    </div>
  );
}
