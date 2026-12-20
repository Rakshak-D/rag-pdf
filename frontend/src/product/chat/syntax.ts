/* Light syntax colouring for code in answers: comments, strings, numbers and keywords for the
   languages that come up in coursework. It splits text into tokens; it never builds markup. */

export type TokenKind = "kw" | "str" | "com" | "num" | "fn" | "ty" | "plain";
export interface Token { kind: TokenKind; text: string }

const C_LIKE = ["if", "else", "for", "while", "do", "switch", "case", "break", "continue", "return", "function", "const", "let", "var", "class", "struct", "enum",
  "new", "delete", "this", "import", "export", "from", "default", "try", "catch", "finally", "throw", "async", "await", "yield", "static", "public", "private",
  "protected", "void", "int", "float", "double", "char", "long", "short", "bool", "boolean", "string", "null", "true", "false", "undefined", "typeof", "instanceof",
  "interface", "type", "extends", "implements", "package", "namespace", "using", "include", "define", "template", "typename", "auto", "fn", "let", "mut", "pub",
  "impl", "trait", "match", "use", "mod", "go", "func", "defer", "chan", "range", "nil", "final", "abstract", "override", "readonly"];
const PYTHON = ["def", "class", "return", "if", "elif", "else", "for", "while", "in", "not", "and", "or", "is", "import", "from", "as", "with", "try", "except",
  "finally", "raise", "lambda", "yield", "pass", "break", "continue", "global", "nonlocal", "assert", "del", "None", "True", "False", "async", "await", "self"];
const SQL = ["select", "from", "where", "group", "by", "order", "having", "join", "left", "right", "inner", "outer", "on", "as", "and", "or", "not", "in", "is", "null",
  "insert", "into", "values", "update", "set", "delete", "create", "table", "drop", "alter", "index", "limit", "offset", "distinct", "union", "all", "count", "sum",
  "avg", "min", "max", "case", "when", "then", "else", "end", "like", "between", "exists", "primary", "key", "foreign", "references", "with"];
const SHELL = ["if", "then", "else", "fi", "for", "do", "done", "while", "case", "esac", "function", "in", "export", "echo", "cd", "ls", "git", "npm", "python", "pip", "sudo"];

interface Grammar { words: Set<string>; line: string[]; block: [string, string] | null; strings: string; fold: boolean; types: boolean }

const GRAMMARS: Record<string, Grammar> = {
  c: { words: new Set(C_LIKE), line: ["//"], block: ["/*", "*/"], strings: "\"'`", fold: false, types: true },
  python: { words: new Set(PYTHON), line: ["#"], block: null, strings: "\"'", fold: false, types: true },
  sql: { words: new Set(SQL), line: ["--"], block: ["/*", "*/"], strings: "\"'", fold: true, types: false },
  shell: { words: new Set(SHELL), line: ["#"], block: null, strings: "\"'", fold: false, types: false },
  json: { words: new Set(["true", "false", "null"]), line: [], block: null, strings: "\"", fold: false, types: false },
  plain: { words: new Set(), line: [], block: null, strings: "", fold: false, types: false },
};
const ALIASES: Record<string, string> = {
  js: "c", javascript: "c", jsx: "c", ts: "c", typescript: "c", tsx: "c", java: "c", c: "c", cpp: "c", "c++": "c", cs: "c", csharp: "c", go: "c", rust: "c", rs: "c",
  kotlin: "c", swift: "c", php: "c", dart: "c", cuda: "c", glsl: "c",
  python: "python", py: "python", ipython: "python", r: "python", julia: "python", ruby: "python", rb: "python",
  sql: "sql", postgresql: "sql", mysql: "sql", sqlite: "sql",
  bash: "shell", sh: "shell", shell: "shell", zsh: "shell", powershell: "shell", ps1: "shell", console: "shell", yaml: "shell", yml: "shell", toml: "shell",
  json: "json", jsonc: "json",
};

export function grammarFor(language: string): string {
  return ALIASES[language.trim().toLowerCase()] ?? "plain";
}

const MAX_CODE = 60_000;

export function highlight(code: string, language: string): Token[] {
  const grammar = GRAMMARS[grammarFor(language)] as Grammar;
  if (grammar === GRAMMARS.plain || code.length > MAX_CODE) return [{ kind: "plain", text: code }];
  const tokens: Token[] = [];
  let plain = "";
  const flush = () => { if (plain) { tokens.push({ kind: "plain", text: plain }); plain = ""; } };
  const push = (kind: TokenKind, text: string) => { flush(); tokens.push({ kind, text }); };
  let i = 0;
  while (i < code.length) {
    const rest = code.slice(i, i + 3);
    const comment = grammar.line.find((marker) => code.startsWith(marker, i));
    if (comment) {
      let end = code.indexOf("\n", i);
      if (end < 0) end = code.length;
      push("com", code.slice(i, end));
      i = end;
      continue;
    }
    if (grammar.block && code.startsWith(grammar.block[0], i)) {
      let end = code.indexOf(grammar.block[1], i + grammar.block[0].length);
      end = end < 0 ? code.length : end + grammar.block[1].length;
      push("com", code.slice(i, end));
      i = end;
      continue;
    }
    const c = code[i] as string;
    if (grammar.strings.includes(c)) {
      const triple = (c === "\"" || c === "'") && grammar === GRAMMARS.python && rest === c.repeat(3);
      let j = i + (triple ? 3 : 1);
      while (j < code.length) {
        if (code[j] === "\\") { j += 2; continue; }
        if (triple ? code.startsWith(c.repeat(3), j) : code[j] === c || (code[j] === "\n" && c !== "`")) break;
        j += 1;
      }
      j = Math.min(code.length, triple ? j + 3 : code[j] === c ? j + 1 : j);
      push("str", code.slice(i, j));
      i = j;
      continue;
    }
    if (/[0-9]/.test(c) && !/[A-Za-z_]/.test(code[i - 1] ?? " ")) {
      const match = /^(0x[0-9a-fA-F_]+|\d[\d_]*(\.\d+)?([eE][+-]?\d+)?)/.exec(code.slice(i, i + 40));
      if (match) { push("num", match[0]); i += match[0].length; continue; }
    }
    if (/[A-Za-z_$]/.test(c)) {
      const match = /^[A-Za-z_$][\w$]*/.exec(code.slice(i, i + 80));
      const word = match?.[0] ?? c;
      const key = grammar.fold ? word.toLowerCase() : word;
      const after = code[i + word.length];
      if (grammar.words.has(key)) push("kw", word);
      else if (after === "(" ) push("fn", word);
      else if (grammar.types && /^[A-Z][a-z]/.test(word)) push("ty", word);
      else plain += word;
      i += word.length;
      continue;
    }
    plain += c;
    i += 1;
  }
  flush();
  return tokens;
}
