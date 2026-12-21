import { Fragment, useMemo, type ReactNode } from "react";
import { linear, matrixBrackets, parseTex, type Node } from "./mathParse";

/* Typeset math from the tree in tex.ts. Everything is an ordinary element with text: no HTML from
   the model is ever inserted. The layout uses the page's own serif; variables lean (italic). */

const TALL = new Set(["frac", "matrix", "sqrt"]);
function height(nodes: Node[]): number {
  let level = 1;
  for (const node of nodes) {
    if (node.t === "frac") level = Math.max(level, 2);
    else if (node.t === "matrix") level = Math.max(level, Math.min(3, 1 + node.rows.length * 0.6));
    else if (node.t === "scripts") level = Math.max(level, height(node.base), node.sub || node.sup ? 1.2 : 1);
    else if (node.t === "delim" || node.t === "group" || node.t === "font") level = Math.max(level, height(node.body));
    else if (node.t === "sqrt") level = Math.max(level, 1.3);
  }
  return level;
}

function list(nodes: Node[], display: boolean, key: string): ReactNode[] {
  return nodes.map((node, i) => <Fragment key={`${key}.${i}`}>{one(node, display, `${key}.${i}`)}</Fragment>);
}

function one(node: Node, display: boolean, key: string): ReactNode {
  switch (node.t) {
    case "ord": return <span className={node.upright || /^[0-9]/.test(node.v) ? "tex-n" : "tex-v"}>{node.v}</span>;
    case "bin": return <span className="tex-bin">{node.v}</span>;
    case "rel": return <span className="tex-rel">{node.v}</span>;
    case "punct": return <span className="tex-punct">{node.v}</span>;
    case "op": return <span className={/[^A-Za-z]/.test(node.v) ? "tex-op tex-op--big" : "tex-op"}>{node.v}</span>;
    case "space": return <span className="tex-space" style={{ width: `${node.em}em` }} />;
    case "text": return <span className="tex-text">{node.v}</span>;
    case "raw": return <span className="tex-raw">{node.v}</span>;
    case "group": return <>{list(node.body, display, key)}</>;
    case "font":
      if (node.kind === "bb" || node.kind === "cal" || node.kind === "scr") return <span className="tex-n">{linear([node])}</span>;
      return <span className={`tex-font tex-font--${node.kind}`}>{list(node.body, display, key)}</span>;
    case "accent": {
      const only = node.body.length === 1 ? node.body[0] : undefined;
      const single = only?.t === "ord" && [...only.v].length === 1;
      // One letter takes the font's own combining mark, which sits where the type designer put it.
      if (single && /^(hat|widehat|bar|tilde|widetilde|dot|ddot|check|breve|acute|grave)$/.test(node.kind)) {
        return <span className="tex-v">{linear([node]).normalize("NFC")}</span>;
      }
      const mark = ({ hat: "^", widehat: "^", bar: "‾", overline: "‾", vec: "→", overrightarrow: "→", dot: "˙", ddot: "¨", tilde: "~", widetilde: "~", underline: "_" } as Record<string, string>)[node.kind] ?? "ˆ";
      return <span className={`tex-accent${node.kind === "underline" ? " tex-accent--under" : ""}`}><span className="tex-accent-mark" aria-hidden="true">{mark}</span>{list(node.body, display, key)}</span>;
    }
    case "frac":
      return <span className="tex-frac"><span className="tex-num">{list(node.n, display, `${key}n`)}</span><span className="tex-den">{list(node.d, display, `${key}d`)}</span></span>;
    case "sqrt":
      return <span className="tex-sqrt">{node.index ? <span className="tex-index">{list(node.index, false, `${key}i`)}</span> : null}<span className="tex-radix" aria-hidden="true">√</span><span className="tex-rad">{list(node.body, display, `${key}r`)}</span></span>;
    case "scripts": {
      const first = node.base[0];
      const limits = display && node.base.length === 1 && first?.t === "op" && first.limits;
      const base = list(node.base, display, `${key}b`);
      if (limits) {
        return (
          <span className="tex-limits">
            {node.sup ? <span className="tex-above">{list(node.sup, false, `${key}u`)}</span> : <span />}
            <span className="tex-base">{base}</span>
            {node.sub ? <span className="tex-below">{list(node.sub, false, `${key}l`)}</span> : <span />}
          </span>
        );
      }
      return (
        <span className={first?.t === "op" && node.base.length === 1 ? "tex-scripted tex-scripted--op" : "tex-scripted"}>
          {base}
          {node.sup && node.sub ? (
            <span className="tex-both"><span className="tex-sup">{list(node.sup, false, `${key}u`)}</span><span className="tex-sub">{list(node.sub, false, `${key}l`)}</span></span>
          ) : node.sup ? <span className="tex-sup">{list(node.sup, false, `${key}u`)}</span>
            : <span className="tex-sub">{list(node.sub ?? [], false, `${key}l`)}</span>}
        </span>
      );
    }
    case "delim": {
      const level = height(node.body);
      const style = { fontSize: `${Math.min(2.6, 1 + (level - 1) * 0.55)}em` };
      return (
        <span className="tex-delim">
          {node.left ? <span className="tex-fence" style={style} aria-hidden="true">{node.left}</span> : null}
          <span className="tex-inner">{list(node.body, display, key)}</span>
          {node.right ? <span className="tex-fence" style={style} aria-hidden="true">{node.right}</span> : null}
        </span>
      );
    }
    case "matrix": {
      const [left, right] = matrixBrackets(node.env);
      const columns = Math.max(1, ...node.rows.map((row) => row.length));
      const aligned = node.env.startsWith("align") || node.env === "aligned" || node.env === "split";
      const plain = aligned || node.env.startsWith("gather") || node.env.startsWith("equation");
      return (
        <span className={`tex-matrix tex-matrix--${plain ? "plain" : node.env === "cases" ? "cases" : "grid"}`} data-open={left} data-close={right}>
          <span className="tex-cells" style={{ gridTemplateColumns: `repeat(${columns}, auto)` }}>
            {node.rows.map((row, r) => Array.from({ length: columns }, (_, c) => (
              <span key={`${r}-${c}`} className={`tex-cell${aligned && c % 2 === 0 ? " tex-cell--right" : ""}${node.env === "cases" ? " tex-cell--left" : ""}`}>{list(row[c] ?? [], display, `${key}.${r}.${c}`)}</span>
            )))}
          </span>
        </span>
      );
    }
  }
}

export function Tex({ source, display = false }: { source: string; display?: boolean }) {
  const parsed = useMemo(() => parseTex(source), [source]);
  const text = useMemo(() => linear(parsed.nodes).normalize("NFC"), [parsed]);
  const tall = display || parsed.nodes.some((node) => TALL.has(node.t));
  return (
    <span className={`tex${display ? " tex--display" : ""}${tall ? " tex--tall" : ""}`} role="math" aria-label={text} title={parsed.unsupported.length ? `Not typeset: ${parsed.unsupported.join(" ")}` : undefined}>
      <span aria-hidden="true">{list(parsed.nodes, display, "t")}</span>
    </span>
  );
}
