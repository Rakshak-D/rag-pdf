import { describe, expect, it } from "vitest";
import { parseTex, texToText } from "../chat/mathParse";

/** The same vectors are checked against the Android port (android/app/src/main/java/app/ragpdf/Tex.java). */
export const VECTORS: Array<[string, string]> = [
  ["x^2 + y^2 = z^2", "x² + y² = z²"],
  ["\\frac{a}{b}", "a/b"],
  ["\\frac{a+b}{c}", "(a + b)/c"],
  ["\\alpha_i \\leq \\beta", "αᵢ ≤ β"],
  ["\\sum_{i=1}^{n} x_i", "∑ᵢ₌₁ⁿ xᵢ"],
  ["\\sqrt{x^2+1}", "√(x² + 1)"],
  ["\\mathbb{R}^n", "ℝⁿ"],
  ["e^{i\\pi} + 1 = 0", "e^(iπ) + 1 = 0"],
  ["\\nabla_\\theta J(\\theta)", "∇_θ J(θ)"],
  ["\\hat{y}", "ŷ"],
  ["\\text{softmax}(z)_i = \\frac{e^{z_i}}{\\sum_j e^{z_j}}", "softmax(z)ᵢ = (e^(zᵢ))/(∑ⱼ e^(zⱼ))"],
  ["\\begin{pmatrix} 1 & 0 \\\\ 0 & 1 \\end{pmatrix}", "⎛ 1  0 ⎞\n⎝ 0  1 ⎠"],
  ["P(A \\mid B)", "P(A ∣ B)"],
  ["\\left( \\frac{1}{2} \\right)", "(1/2)"],
  ["\\int_0^1 x\\,dx", "∫₀¹ x dx"],
];

describe("TeX subset", () => {
  it.each(VECTORS)("reads %s", (source, expected) => {
    expect(texToText(source)).toBe(expected);
  });

  it("keeps an unsupported command as its own source and reports it", () => {
    const parsed = parseTex("\\foo{x} + 1");
    expect(parsed.unsupported).toContain("\\foo");
    expect(texToText("\\foo{x} + 1")).toContain("\\foo");
  });

  it("stops on deeply nested input instead of exhausting memory", () => {
    const hostile = "{".repeat(5000) + "x" + "}".repeat(5000);
    expect(() => parseTex(hostile)).not.toThrow();
    expect(() => parseTex("\\frac".repeat(3000))).not.toThrow();
  });

  it("never produces markup from model text", () => {
    const text = texToText("\\text{<script>alert(1)</script>}");
    expect(text).toBe("<script>alert(1)</script>"); // plain data: React renders it as text
  });
});
