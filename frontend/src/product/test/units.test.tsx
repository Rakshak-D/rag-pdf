import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import { Markdown, parseBlocks } from "../chat/Markdown";
import { conversationGroup, documentState, errorText, formatBytes } from "../format";
import { documentRecord } from "./fakeServer";

describe("Markdown", () => {
  it("renders structure and turns in-range citations into buttons", async () => {
    const onCitation = vi.fn();
    render(<Markdown text={"## Summary\n- The rover landed [1].\n- Power was 110 W [2][7].\n\n| A | B |\n|---|---|\n| 1 | 2 |"} sourceCount={2} onCitation={onCitation} />);
    expect(screen.getByRole("heading", { name: "Summary" })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("table")).toBeInTheDocument();
    const buttons = screen.getAllByRole("button", { name: /^Source \d/ });
    expect(buttons.map((button) => button.textContent)).toEqual(["1", "2"]); // [7] points at no source and is dropped
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual(["1", "2", "Copy", "Expand"]); // the table's own controls
    await userEvent.click(buttons[1]!);
    expect(onCitation).toHaveBeenCalledWith(2);
  });

  it("never interprets model output as markup", () => {
    const { container } = render(<Markdown text={'<img src=x onerror="alert(1)"> <script>bad()</script> [link](javascript:alert(1))'} sourceCount={0} />);
    expect(container.querySelector("img, script")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(container.textContent).toContain("<script>bad()</script>");
  });

  it("parses code fences and quotes", () => {
    expect(parseBlocks("```\nx = 1\n```\n> quoted").map((block) => block.kind)).toEqual(["code", "quote"]);
  });
});

describe("plain-language status", () => {
  it("describes each document state", () => {
    expect(documentState(documentRecord()).label).toBe("Ready");
    expect(documentState(documentRecord({ status: "processing", stage: "embedding", progress: 0.42 })).label).toBe("Indexing 42%");
    expect(documentState(documentRecord({ status: "queued", error_code: "ollama_unreachable" })).label).toBe("Waiting for Ollama to start");
    expect(documentState(documentRecord({ status: "failed", error_code: "password_protected" })).detail).toMatch(/password-protected/);
    expect(documentState(documentRecord({ chunk_count: 0, warnings: ["no_text_layer"] })).detail).toMatch(/scanned/);
  });

  it("formats sizes, groups and errors", () => {
    expect(formatBytes(1536)).toBe("2 KB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
    const now = new Date(2026, 10, 29, 12).getTime();
    expect(conversationGroup(now / 1000, now)).toBe("Today");
    expect(conversationGroup(now / 1000 - 3 * 86400, now)).toBe("Previous 7 days");
    expect(errorText(new ApiError("ollama_unreachable", "", 503))).toMatch(/Ollama is not running/);
    expect(errorText(new Error("x"))).toMatch(/Something went wrong/);
  });
});
