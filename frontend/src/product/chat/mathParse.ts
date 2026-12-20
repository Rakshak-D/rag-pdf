/* A small, safe TeX subset for model answers: fractions, roots, scripts, big operators, Greek and
   symbols, delimiters, matrices and cases, text and fonts. It builds a tree of plain data (no HTML),
   so nothing a model writes can become markup or script. A command that is not supported is kept as
   its own source text and flagged, never dropped or guessed. */

export type Node =
  | { t: "ord"; v: string; upright?: boolean }
  | { t: "bin"; v: string }
  | { t: "rel"; v: string }
  | { t: "op"; v: string; limits: boolean }
  | { t: "punct"; v: string }
  | { t: "frac"; n: Node[]; d: Node[] }
  | { t: "sqrt"; body: Node[]; index: Node[] | null }
  | { t: "scripts"; base: Node[]; sup: Node[] | null; sub: Node[] | null }
  | { t: "group"; body: Node[] }
  | { t: "text"; v: string }
  | { t: "font"; kind: string; body: Node[] }
  | { t: "accent"; kind: string; body: Node[] }
  | { t: "delim"; left: string; right: string; body: Node[] }
  | { t: "matrix"; env: string; rows: Node[][][] }
  | { t: "space"; em: number }
  | { t: "raw"; v: string };

export interface Parsed { nodes: Node[]; unsupported: string[] }

const GREEK: Record<string, string> = {
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ϵ", varepsilon: "ε", zeta: "ζ", eta: "η", theta: "θ", vartheta: "ϑ",
  iota: "ι", kappa: "κ", lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", varpi: "ϖ", rho: "ρ", varrho: "ϱ", sigma: "σ", varsigma: "ς",
  tau: "τ", upsilon: "υ", phi: "ϕ", varphi: "φ", chi: "χ", psi: "ψ", omega: "ω",
  Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π", Sigma: "Σ", Upsilon: "Υ", Phi: "Φ", Psi: "Ψ", Omega: "Ω",
};
const ORD: Record<string, string> = {
  infty: "∞", partial: "∂", nabla: "∇", hbar: "ℏ", ell: "ℓ", emptyset: "∅", varnothing: "∅", forall: "∀", exists: "∃", neg: "¬", lnot: "¬",
  angle: "∠", prime: "′", top: "⊤", bot: "⊥", aleph: "ℵ", Re: "ℜ", Im: "ℑ", wp: "℘", degree: "°", dots: "…", ldots: "…", cdots: "⋯",
  vdots: "⋮", ddots: "⋱", imath: "ı", jmath: "ȷ", square: "□", triangle: "△", checkmark: "✓", lVert: "‖", rVert: "‖", Vert: "‖",
};
const BIN: Record<string, string> = {
  pm: "±", mp: "∓", times: "×", div: "÷", cdot: "·", ast: "∗", star: "⋆", circ: "∘", bullet: "•", cup: "∪", cap: "∩", setminus: "∖",
  wedge: "∧", land: "∧", vee: "∨", lor: "∨", oplus: "⊕", ominus: "⊖", otimes: "⊗", oslash: "⊘", odot: "⊙", dagger: "†", uplus: "⊎",
};
const REL: Record<string, string> = {
  leq: "≤", le: "≤", geq: "≥", ge: "≥", neq: "≠", ne: "≠", approx: "≈", equiv: "≡", sim: "∼", simeq: "≃", cong: "≅", propto: "∝",
  ll: "≪", gg: "≫", in: "∈", notin: "∉", ni: "∋", subset: "⊂", supset: "⊃", subseteq: "⊆", supseteq: "⊇", perp: "⊥", parallel: "∥",
  to: "→", rightarrow: "→", leftarrow: "←", gets: "←", leftrightarrow: "↔", Rightarrow: "⇒", Leftarrow: "⇐", Leftrightarrow: "⇔",
  iff: "⇔", implies: "⇒", mapsto: "↦", longrightarrow: "⟶", longleftarrow: "⟵", uparrow: "↑", downarrow: "↓", rightleftharpoons: "⇌",
  models: "⊨", mid: "∣", vdash: "⊢", prec: "≺", succ: "≻", asymp: "≍", doteq: "≐",
};
const BIGOP: Record<string, string> = { sum: "∑", prod: "∏", coprod: "∐", int: "∫", iint: "∬", iiint: "∭", oint: "∮", bigcup: "⋃", bigcap: "⋂", bigoplus: "⨁", bigotimes: "⨂", bigvee: "⋁", bigwedge: "⋀" };
const NAMED_OPS = new Set(["sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "log", "ln", "lg", "exp", "lim",
  "limsup", "liminf", "max", "min", "sup", "inf", "arg", "det", "dim", "gcd", "deg", "ker", "hom", "Pr", "mod", "argmax", "argmin", "softmax", "tr", "rank", "diag"]);
const LIMIT_OPS = new Set(["lim", "limsup", "liminf", "max", "min", "sup", "inf", "arg", "argmax", "argmin", "det", "gcd", "Pr"]);
const SPACE: Record<string, number> = { ",": 0.17, ":": 0.22, ";": 0.28, "!": -0.17, " ": 0.28, quad: 1, qquad: 2, enspace: 0.5, thinspace: 0.17 };
const FONTS = new Set(["mathbf", "mathrm", "mathit", "mathsf", "mathtt", "mathcal", "mathbb", "mathfrak", "boldsymbol", "bm", "mathscr", "operatorname", "mathnormal"]);
const ACCENTS = new Set(["hat", "bar", "overline", "vec", "dot", "ddot", "tilde", "widehat", "widetilde", "underline", "overrightarrow", "check", "breve", "acute", "grave"]);
const SIZES = new Set(["big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr", "Biggl", "Biggr", "displaystyle", "textstyle", "scriptstyle", "limits", "nolimits"]);
const DELIMS: Record<string, string> = { "(": "(", ")": ")", "[": "[", "]": "]", "|": "|", ".": "", "<": "⟨", ">": "⟩", "/": "/",
  lbrace: "{", rbrace: "}", "{": "{", "}": "}", langle: "⟨", rangle: "⟩", lceil: "⌈", rceil: "⌉", lfloor: "⌊", rfloor: "⌋", vert: "|", Vert: "‖", "\\": "\\" };
const ENVS: Record<string, [string, string]> = {
  matrix: ["", ""], pmatrix: ["(", ")"], bmatrix: ["[", "]"], Bmatrix: ["{", "}"], vmatrix: ["|", "|"], Vmatrix: ["‖", "‖"],
  cases: ["{", ""], array: ["", ""], align: ["", ""], "align*": ["", ""], aligned: ["", ""], split: ["", ""], gather: ["", ""], "gather*": ["", ""],
  equation: ["", ""], "equation*": ["", ""], smallmatrix: ["", ""],
};

const MAX_DEPTH = 24;
const MAX_NODES = 6000;

interface Token { k: "cmd" | "char" | "open" | "close" | "sup" | "sub" | "amp" | "rowend"; v: string; sp?: boolean }

function tokenize(source: string): Token[] {
  const out: Token[] = [];
  let i = 0;
  let space = false;
  const add = (token: Token) => { if (space) token.sp = true; space = false; out.push(token); };
  while (i < source.length) {
    const c = source[i] as string;
    if (c === "\\") {
      const rest = source.slice(i + 1);
      const word = /^[A-Za-z]+\*?/.exec(rest);
      if (word) { add({ k: "cmd", v: word[0] }); i += 1 + word[0].length; continue; }
      const sym = rest[0];
      if (sym === "\\") add({ k: "rowend", v: "\\\\" });
      else if (sym !== undefined) add({ k: "cmd", v: sym });
      i += 2;
      continue;
    }
    if (c === "{") add({ k: "open", v: c });
    else if (c === "}") add({ k: "close", v: c });
    else if (c === "^") add({ k: "sup", v: c });
    else if (c === "_") add({ k: "sub", v: c });
    else if (c === "&") add({ k: "amp", v: c });
    else if (c === "%") { while (i < source.length && source[i] !== "\n") i += 1; continue; }
    else if (/\s/.test(c)) { space = true; i += 1; continue; }
    else add({ k: "char", v: c });
    i += 1;
  }
  return out;
}

class Parser {
  pos = 0;
  nodes = 0;
  unsupported = new Set<string>();
  constructor(private tokens: Token[]) {}

  private peek(): Token | undefined { return this.tokens[this.pos]; }

  /** Parse until `stop` says to end (not consuming it), a closing brace, or the input ends. */
  sequence(depth: number, stop: (token: Token) => boolean): Node[] {
    const out: Node[] = [];
    if (depth > MAX_DEPTH) { this.pos = this.tokens.length; return [{ t: "raw", v: "…" }]; }
    for (;;) {
      const token = this.peek();
      if (!token || token.k === "close" || stop(token)) break;
      if (++this.nodes > MAX_NODES) { this.pos = this.tokens.length; out.push({ t: "raw", v: "…" }); break; }
      const atom = this.atom(depth);
      if (atom) out.push(this.scripts(atom, depth));
    }
    return out;
  }

  private scripts(base: Node, depth: number): Node {
    let sup: Node[] | null = null;
    let sub: Node[] | null = null;
    for (;;) {
      const token = this.peek();
      if (token?.k === "sup" && !sup) { this.pos += 1; sup = this.argument(depth); }
      else if (token?.k === "sub" && !sub) { this.pos += 1; sub = this.argument(depth); }
      else break;
    }
    return sup || sub ? { t: "scripts", base: [base], sup, sub } : base;
  }

  /** One braced group or one token. */
  argument(depth: number): Node[] {
    const token = this.peek();
    if (!token) return [];
    if (token.k === "open") {
      this.pos += 1;
      const body = this.sequence(depth + 1, () => false);
      if (this.peek()?.k === "close") this.pos += 1;
      return body;
    }
    const atom = this.atom(depth);
    return atom ? [atom] : [];
  }

  private literal(): string {
    const token = this.peek();
    if (!token) return "";
    if (token.k === "open") {
      this.pos += 1;
      let text = "";
      while (this.peek() && this.peek()?.k !== "close") {
        const piece = this.tokens[this.pos] as Token;
        // Text keeps its spaces; math ignores them.
        text += (piece.sp && text ? " " : "") + this.rawOf(piece);
        this.pos += 1;
      }
      if (this.peek()?.k === "close") this.pos += 1;
      return text;
    }
    this.pos += 1;
    return this.rawOf(token);
  }

  private rawOf(token: Token): string {
    return token.k === "cmd" ? `\\${token.v}` : token.k === "rowend" ? "\\\\" : token.v;
  }

  private delimiter(): string {
    const token = this.peek();
    if (!token) return "";
    this.pos += 1;
    if (token.k === "char") return DELIMS[token.v] ?? token.v;
    if (token.k === "open") return "{";
    if (token.k === "close") return "}";
    if (token.k === "cmd") return DELIMS[token.v] ?? "";
    return "";
  }

  private atom(depth: number): Node | null {
    const token = this.peek();
    if (!token) return null;
    this.pos += 1;
    switch (token.k) {
      case "open": {
        const body = this.sequence(depth + 1, () => false);
        if (this.peek()?.k === "close") this.pos += 1;
        return { t: "group", body };
      }
      case "close": return null;
      case "sup": case "sub": return { t: "raw", v: token.v };
      case "amp": case "rowend": return null;
      case "char": return this.character(token.v);
      case "cmd": return this.command(token.v, depth);
    }
  }

  private character(c: string): Node {
    if (/[0-9]/.test(c)) {
      let digits = c;
      for (;;) {
        const next = this.peek();
        if (next?.k === "char" && /[0-9.]/.test(next.v) && !(next.v === "." && !/[0-9]/.test(this.tokens[this.pos + 1]?.v ?? ""))) { digits += next.v; this.pos += 1; }
        else break;
      }
      return { t: "ord", v: digits, upright: true };
    }
    if ("+-".includes(c)) return { t: "bin", v: c === "-" ? "−" : c };
    if ("=<>".includes(c)) return { t: "rel", v: c };
    if (c === "*") return { t: "bin", v: "∗" };
    if (",;".includes(c)) return { t: "punct", v: c };
    if (c === "'") return { t: "ord", v: "′", upright: true };
    if (c === "|") return { t: "ord", v: "|", upright: true };
    if ("()[]!?.:/".includes(c)) return { t: "ord", v: c, upright: true };
    if (c === "~") return { t: "space", em: 0.28 };
    return { t: "ord", v: c };
  }

  private command(name: string, depth: number): Node | null {
    if (GREEK[name]) return { t: "ord", v: GREEK[name] as string };
    if (ORD[name]) return { t: "ord", v: ORD[name] as string, upright: true };
    if (BIN[name]) return { t: "bin", v: BIN[name] as string };
    if (REL[name]) return { t: "rel", v: REL[name] as string };
    if (BIGOP[name]) return { t: "op", v: BIGOP[name] as string, limits: !name.includes("int") };
    if (NAMED_OPS.has(name)) return { t: "op", v: name, limits: LIMIT_OPS.has(name) };
    if (name in SPACE) return { t: "space", em: SPACE[name] as number };
    if (SIZES.has(name)) return null;
    if (name === "frac" || name === "dfrac" || name === "tfrac" || name === "cfrac") {
      const n = this.argument(depth + 1);
      const d = this.argument(depth + 1);
      return { t: "frac", n, d };
    }
    if (name === "binom" || name === "choose") {
      const n = this.argument(depth + 1);
      const d = this.argument(depth + 1);
      return { t: "delim", left: "(", right: ")", body: [{ t: "frac", n, d }] };
    }
    if (name === "sqrt") {
      let index: Node[] | null = null;
      if (this.peek()?.k === "char" && this.peek()?.v === "[") {
        this.pos += 1;
        index = this.sequence(depth + 1, (t) => t.k === "char" && t.v === "]");
        if (this.peek()?.v === "]") this.pos += 1;
      }
      return { t: "sqrt", body: this.argument(depth + 1), index };
    }
    if (name === "text" || name === "mbox" || name === "textrm" || name === "textit" || name === "textbf" || name === "hbox") {
      return { t: "text", v: this.literal() };
    }
    if (FONTS.has(name)) {
      const body = this.argument(depth + 1);
      if (name === "operatorname") return { t: "op", v: body.map((n) => linear([n])).join(""), limits: false };
      return { t: "font", kind: name.replace("math", "").replace("boldsymbol", "bf").replace("bm", "bf"), body };
    }
    if (ACCENTS.has(name)) return { t: "accent", kind: name, body: this.argument(depth + 1) };
    if (name === "left") {
      const left = this.delimiter();
      const body = this.sequence(depth + 1, (t) => t.k === "cmd" && t.v === "right");
      let right = "";
      if (this.peek()?.k === "cmd" && this.peek()?.v === "right") { this.pos += 1; right = this.delimiter(); }
      return { t: "delim", left, right, body };
    }
    if (name === "right") return null;
    if (name === "begin") return this.environment(depth);
    if (name === "end") { this.literal(); return null; }
    if (name === "\\") return null;
    if (name === "{" || name === "}" || name === "|" || name === "&" || name === "%" || name === "$" || name === "#" || name === "_") {
      return { t: "ord", v: name === "|" ? "‖" : name, upright: true };
    }
    if (name === "tag" || name === "label" || name === "nonumber" || name === "notag") { if (name === "tag" || name === "label") this.literal(); return null; }
    if (name === "color" || name === "textcolor") { this.literal(); return name === "textcolor" ? { t: "group", body: this.argument(depth + 1) } : null; }
    if (name === "stackrel" || name === "overset") {
      const above = this.argument(depth + 1);
      const base = this.argument(depth + 1);
      return { t: "scripts", base, sup: above, sub: null };
    }
    if (name === "underset") {
      const below = this.argument(depth + 1);
      const base = this.argument(depth + 1);
      return { t: "scripts", base, sup: null, sub: below };
    }
    if (name === "xrightarrow" || name === "xleftarrow") {
      return { t: "scripts", base: [{ t: "rel", v: name === "xrightarrow" ? "→" : "←" }], sup: this.argument(depth + 1), sub: null };
    }
    this.unsupported.add(`\\${name}`);
    return { t: "raw", v: `\\${name}` };
  }

  private environment(depth: number): Node | null {
    const env = this.literal();
    if (!ENVS[env]) this.unsupported.add(`\\begin{${env}}`);
    if (env === "array" && this.peek()?.k === "open") this.literal(); // the column specification
    const rows: Node[][][] = [];
    let cell: Node[] = [];
    let row: Node[][] = [];
    for (;;) {
      const token = this.peek();
      if (!token) break;
      if (token.k === "cmd" && token.v === "end") { this.pos += 1; this.literal(); break; }
      if (token.k === "amp") { this.pos += 1; row.push(cell); cell = []; continue; }
      if (token.k === "rowend") { this.pos += 1; row.push(cell); cell = []; rows.push(row); row = []; continue; }
      if (token.k === "close") { this.pos += 1; continue; }
      if (++this.nodes > MAX_NODES || depth > MAX_DEPTH) { this.pos = this.tokens.length; break; }
      const atom = this.atom(depth + 1);
      if (atom) cell.push(this.scripts(atom, depth + 1));
    }
    row.push(cell);
    rows.push(row);
    return { t: "matrix", env, rows: rows.filter((r) => r.some((c) => c.length > 0)) };
  }
}

export function parseTex(source: string): Parsed {
  const tokens = tokenize(source.slice(0, 4000));
  const parser = new Parser(tokens);
  const nodes: Node[] = [];
  while (parser.pos < tokens.length) {
    const found = parser.sequence(0, () => false);
    nodes.push(...found);
    if (parser.pos < tokens.length) parser.pos += 1; // a stray closing brace
  }
  return { nodes, unsupported: [...parser.unsupported] };
}

export function matrixBrackets(env: string): [string, string] { return ENVS[env] ?? ["", ""]; }

/* ---------- Plain text: for screen readers, copying and the Android port ---------- */

const SUP: Record<string, string> = { "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹", "+": "⁺", "−": "⁻", "-": "⁻", "=": "⁼", "(": "⁽", ")": "⁾", n: "ⁿ", i: "ⁱ", T: "ᵀ", x: "ˣ", y: "ʸ", a: "ᵃ", b: "ᵇ", c: "ᶜ", d: "ᵈ", e: "ᵉ", k: "ᵏ", m: "ᵐ", p: "ᵖ", t: "ᵗ", "′": "′" };
const SUB: Record<string, string> = { "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉", "+": "₊", "−": "₋", "-": "₋", "=": "₌", "(": "₍", ")": "₎", a: "ₐ", e: "ₑ", h: "ₕ", i: "ᵢ", j: "ⱼ", k: "ₖ", l: "ₗ", m: "ₘ", n: "ₙ", o: "ₒ", p: "ₚ", r: "ᵣ", s: "ₛ", t: "ₜ", u: "ᵤ", v: "ᵥ", x: "ₓ" };
const BB: Record<string, string> = { R: "ℝ", N: "ℕ", Z: "ℤ", Q: "ℚ", C: "ℂ", P: "ℙ", E: "𝔼", H: "ℍ", "1": "𝟙" };
const CAL: Record<string, string> = { L: "ℒ", H: "ℋ", F: "ℱ", N: "𝒩", O: "𝒪", D: "𝒟", S: "𝒮", P: "𝒫", R: "ℛ", B: "ℬ", E: "ℰ", I: "ℐ", M: "ℳ", X: "𝒳", Y: "𝒴", Z: "𝒵" };
const COMBINING: Record<string, string> = { hat: "\u0302", widehat: "\u0302", bar: "\u0304", overline: "\u0305", vec: "\u20d7", overrightarrow: "\u20d7", dot: "\u0307", ddot: "\u0308",
  tilde: "\u0303", widetilde: "\u0303", underline: "\u0332", check: "\u030c", breve: "\u0306", acute: "\u0301", grave: "\u0300" };

function script(text: string, table: Record<string, string>, mark: string): string {
  if (!text) return "";
  const chars = [...text];
  if (chars.every((c) => table[c])) return chars.map((c) => table[c]).join("");
  return chars.length === 1 ? `${mark}${text}` : `${mark}(${text})`;
}

function wrap(text: string): string {
  return text.length <= 1 || /^[\p{L}\p{N}.′]+$/u.test(text) && [...text].length <= 3 ? text : `(${text})`;
}

function gridText(rows: string[][], left: string, right: string): string {
  const widths: number[] = [];
  rows.forEach((row) => row.forEach((cell, i) => { widths[i] = Math.max(widths[i] ?? 0, [...cell].length); }));
  const lines = rows.map((row) => row.map((cell, i) => cell + " ".repeat((widths[i] ?? 0) - [...cell].length)).join("  "));
  if (lines.length === 1) return `${left || "["}${lines[0]}${right || "]"}`;
  const top = left === "(" ? "⎛" : left === "[" ? "⎡" : left === "{" ? "⎧" : left === "|" ? "│" : left === "‖" ? "║" : "";
  const mid = left === "(" ? "⎜" : left === "[" ? "⎢" : left === "{" ? "⎨" : left === "|" ? "│" : left === "‖" ? "║" : "";
  const bot = left === "(" ? "⎝" : left === "[" ? "⎣" : left === "{" ? "⎩" : left === "|" ? "│" : left === "‖" ? "║" : "";
  const rtop = right === ")" ? "⎞" : right === "]" ? "⎤" : right === "}" ? "⎫" : right === "|" ? "│" : right === "‖" ? "║" : "";
  const rmid = right === ")" ? "⎟" : right === "]" ? "⎥" : right === "}" ? "⎬" : right === "|" ? "│" : right === "‖" ? "║" : "";
  const rbot = right === ")" ? "⎠" : right === "]" ? "⎦" : right === "}" ? "⎭" : right === "|" ? "│" : right === "‖" ? "║" : "";
  return lines.map((line, i) => {
    const first = i === 0, last = i === lines.length - 1;
    const l = lines.length === 2 && left === "{" ? (first ? "⎧" : "⎩") : first ? top : last ? bot : mid;
    const r = first ? rtop : last ? rbot : rmid;
    return `${l}${l ? " " : ""}${line}${r ? " " : ""}${r}`;
  }).join("\n");
}

/** A space after an operator or big symbol unless the next thing brings its own spacing or a bracket. */
function gapAfter(next: Node | undefined): string {
  if (!next) return "";
  if (next.t === "bin" || next.t === "rel" || next.t === "punct" || next.t === "space" || next.t === "delim") return "";
  if (next.t === "ord" && (next.v === "(" || next.v === "[")) return "";
  return " ";
}

/** Math as readable Unicode text. Fractions become a/b, powers use superscripts where they exist,
 *  matrices become aligned rows. */
export function linear(nodes: Node[]): string {
  let out = "";
  nodes.forEach((node, index) => {
    const prev = nodes[index - 1];
    switch (node.t) {
      case "ord": out += node.v; break;
      case "bin": out += ` ${node.v} `; break;
      case "rel": out += ` ${node.v} `; break;
      case "punct": out += `${node.v} `; break;
      case "op": out += (prev && prev.t !== "bin" && prev.t !== "rel" && prev.t !== "punct" && out && !out.endsWith(" ") ? " " : "") + node.v + gapAfter(nodes[index + 1]); break;
      case "space": if (node.em >= 0.15) out += " "; break;
      case "text": out += node.v; break;
      case "raw": out += node.v; break;
      case "group": out += linear(node.body); break;
      case "font": {
        const inner = linear(node.body);
        out += node.kind === "bb" ? [...inner].map((c) => BB[c] ?? c).join("")
          : node.kind === "cal" || node.kind === "scr" ? [...inner].map((c) => CAL[c] ?? c).join("") : inner;
        break;
      }
      case "accent": {
        const inner = linear(node.body);
        const mark = COMBINING[node.kind] ?? "";
        out += [...inner].length === 1 ? inner + mark : node.kind === "overline" || node.kind === "bar" ? `${inner}\u0305` : `${inner}${mark}`;
        break;
      }
      case "frac": { out += `${wrap(linear(node.n))}/${wrap(linear(node.d))}`; break; }
      case "sqrt": {
        const body = linear(node.body);
        const index = node.index ? linear(node.index) : "";
        out += `${index === "3" ? "∛" : index === "4" ? "∜" : index ? `${script(index, SUP, "^")}√` : "√"}${[...body].length <= 1 || /^[\p{L}\p{N}.]+$/u.test(body) ? body : `(${body})`}`;
        break;
      }
      case "scripts": {
        const base = linear(node.base);
        const sup = node.sup ? script(linear(node.sup).replace(/ /g, ""), SUP, "^") : "";
        const sub = node.sub ? script(linear(node.sub).replace(/ /g, ""), SUB, "_") : "";
        const next = nodes[index + 1];
        const operator = node.base.length === 1 && node.base[0]?.t === "op";
        const fallback = sup.startsWith("^") || sub.startsWith("_");
        out += base + sub + sup + (operator ? gapAfter(next) : fallback && next && /^(ord|op|text|frac|sqrt|group|font|accent)$/.test(next.t) ? " " : "");
        break;
      }
      case "delim": out += `${node.left}${linear(node.body)}${node.right}`; break;
      case "matrix": {
        const [left, right] = matrixBrackets(node.env);
        const rows = node.rows.map((row) => row.map((cell) => linear(cell).trim()));
        if (node.env === "cases") {
          out += gridText(rows.map((r) => [r.join("   ")]), "{", "");
        } else if (node.env.startsWith("align") || node.env === "aligned" || node.env === "split" || node.env.startsWith("gather") || node.env.startsWith("equation")) {
          out += rows.map((r) => r.join(" ")).join("\n");
        } else out += gridText(rows, left, right);
        break;
      }
    }
  });
  if (!out.includes("\n")) out = out.replace(/ {2,}/g, " ");
  return out.replace(/^ +| +$/g, "");
}

export function texToText(source: string): string { return linear(parseTex(source).nodes).normalize("NFC"); }
