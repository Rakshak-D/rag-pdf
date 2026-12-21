import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Markdown, numericColumns, parseBlocks } from "../chat/Markdown";
import { highlight } from "../chat/syntax";

const plain = { sourceCount: 0 } as const;

describe("technical answers", () => {
  it("typesets inline and displayed mathematics and keeps currency as text", () => {
    const { container } = render(<Markdown {...plain} text={"Take $x^2$ and \\(y_i\\). A panel costs $5 and $10.\n\n$$\\frac{a}{b}$$"} />);
    expect(container.querySelectorAll(".tex").length).toBe(3);
    expect(container.textContent).toContain("$5 and $10");
    expect(screen.getAllByRole("math").map((node) => node.getAttribute("aria-label"))).toEqual(["x²", "yᵢ", "a/b"]);
    expect(container.querySelector(".prose__math")).not.toBeNull();
  });

  it("replaces incomplete streamed math with one accessible equation on completion", () => {
    const { container, rerender } = render(<Markdown {...plain} text="$$" />);
    for (const partial of ["\\frac", "\\frac{a}", "\\frac{a}{b}"]) {
      rerender(<Markdown {...plain} text={"$$" + partial} />);
      expect(container.querySelector(".prose__math--pending")).toHaveTextContent(partial);
      expect(screen.queryByRole("math")).toBeNull();
    }
    rerender(<Markdown {...plain} text="$$\frac{a}{b}$$" />);
    expect(screen.getByRole("math")).toHaveAttribute("aria-label", "a/b");
    expect(container.querySelector(".prose__math--pending")).toBeNull();
  });

  it("reads multi-line display mathematics and environments", () => {
    const blocks = parseBlocks("$$\n\\sum_i x_i\n$$\n\n\\begin{bmatrix} 1 & 2 \\\\ 3 & 4 \\end{bmatrix}\n\n\\[ a = b \\]");
    expect(blocks.map((block) => block.kind)).toEqual(["math", "math", "math"]);
    expect(blocks.every((block) => block.kind === "math" && !block.open)).toBe(true);
  });

  it("keeps a formula that is still being written as source until it closes", () => {
    const { container } = render(<Markdown {...plain} text={"Result:\n\n$$\\frac{a}{"} />);
    expect(container.querySelector(".prose__math--pending")?.textContent).toBe("\\frac{a}{");
    expect(container.querySelector(".tex")).toBeNull();
  });

  it("highlights fenced code by language and copies it", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    const { container } = render(<Markdown {...plain} text={"```python\ndef f(x):  # square\n    return x ** 2\n```"} />);
    expect(container.querySelector(".tok--kw")?.textContent).toBe("def");
    expect(container.querySelector(".tok--com")?.textContent).toBe("# square");
    await userEvent.click(screen.getByRole("button", { name: "Copy code" }));
    expect(write).toHaveBeenCalledWith("def f(x):  # square\n    return x ** 2");
  });

  it("shows no copy control while a code block is still arriving", () => {
    render(<Markdown {...plain} text={"```js\nconst a = 1;"} />);
    expect(screen.queryByRole("button", { name: /copy code/i })).toBeNull();
  });

  it("nests lists by indentation, including across blank lines", () => {
    const { container } = render(<Markdown {...plain} text={"1. First\n   - a\n   - b\n\n2. Second\n   1. inner"} />);
    expect(container.querySelectorAll("ol > li > ul > li").length).toBe(2);
    expect(container.querySelectorAll("ol > li > ol > li").length).toBe(1);
    expect(container.querySelectorAll("ol > li").length).toBe(3);
  });

  it("turns long bare links into wrapping links, never other schemes", () => {
    const { container } = render(<Markdown {...plain} text={"See https://example.org/a/b?c=d and javascript:alert(1) and [x](https://example.org)."} />);
    const links = [...container.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    expect(links).toEqual(["https://example.org/a/b?c=d", "https://example.org"]);
  });

  it("never lets model output through as markup, even from inside mathematics", () => {
    const { container } = render(<Markdown {...plain} text={"$\\text{<img src=x onerror=alert(1)>}$ and $$\\href{javascript:alert(1)}{x}$$"} />);
    expect(container.querySelector("img, script, a")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });

  it("flags a command it cannot typeset instead of guessing", () => {
    const { container } = render(<Markdown {...plain} text={"$\\weirdcommand{x}$"} />);
    expect(container.querySelector(".tex-raw")?.textContent).toBe("\\weirdcommand");
    expect(container.querySelector(".tex")?.getAttribute("title")).toMatch(/Not typeset/);
  });

  it("puts wide tables in their own scrolling, focusable region", () => {
    render(<Markdown {...plain} text={"| a | b |\n|---|---|\n| 1 | 2 |"} />);
    expect(screen.getByRole("region", { name: "Table" })).toHaveAttribute("tabindex", "0");
  });
});

describe("syntax colouring", () => {
  it("handles strings, numbers and unknown languages without losing text", () => {
    const code = 'x = "a # not a comment" + 42';
    expect(highlight(code, "python").map((token) => token.text).join("")).toBe(code);
    expect(highlight(code, "python").find((token) => token.kind === "str")?.text).toBe('"a # not a comment"');
    expect(highlight("anything", "klingon")).toEqual([{ kind: "plain", text: "anything" }]);
  });

  it("lines numeric columns up on the right and copies a table or an equation as its source", async () => {
    expect(numericColumns(["A", "B", "C"], [["x", "1,204", "9.4 MB"], ["y", "−3", "12%"]])).toEqual([false, true, true]); // a unit after the number still counts
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    const { container } = render(<Markdown {...plain} text={"| Name | Count |\n|---|---|\n| a | 10 |\n| b | 2.5 |\n\n$$\\frac{a}{b}$$"} />);
    expect([...container.querySelectorAll("td.num")].map((cell) => cell.textContent)).toEqual(["10", "2.5"]);
    expect(container.querySelector("th.num")?.textContent).toBe("Count");
    await userEvent.click(screen.getByRole("button", { name: "Copy table" }));
    expect(write).toHaveBeenLastCalledWith("Name\tCount\na\t10\nb\t2.5");
    await userEvent.click(screen.getByRole("button", { name: "Copy LaTeX" }));
    expect(write).toHaveBeenLastCalledWith("\\frac{a}{b}");
  });
});
