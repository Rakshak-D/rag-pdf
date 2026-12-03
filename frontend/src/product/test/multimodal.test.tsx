import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Retrieval, SearchModel, Settings, Source } from "../api/types";
import { AssistantMessage, answerFromMessage } from "../chat/MessageItem";
import { placeAfter } from "../chat/Markdown";
import { describe as describeSearch, SearchSection } from "../settings/SearchSection";
import { assistantMessage, status } from "./fakeServer";

const passage = (n: number, page: number, cited = true): Source => ({
  n, document_id: "a".repeat(24), document_title: "Mars", page, text: `Passage ${n}`, rects: [[0, 0, 10, 10]], cited,
});
const related = (n: number, page: number): Source => ({
  ...passage(n, page, false), kind: "figure", auto: true, supporting: true, extra: false, viewed: false, text: "Sky crane",
});

describe("where a related picture goes", () => {
  it("sits after the first paragraph that cites a passage from its page, else at the end", () => {
    const text = "Launched in 2011 [1].\n\nIt landed by sky crane [2].\n\nMore [2].";
    expect(placeAfter(text, [3], { 3: [2] })).toEqual([[], [3], []]);
    expect(placeAfter(text, [3], { 3: [9] }).flat()).toEqual([]);
    expect(placeAfter("As Figure [3] shows.", [3])).toEqual([[3]]);
  });

  it("is labelled as not examined, carries no citation number and is not counted as searched", () => {
    const answer = answerFromMessage(assistantMessage({
      mode: "documents", content: "It landed by sky crane [1].", sources: [passage(1, 1), passage(2, 2, false), related(3, 1)],
    }));
    render(<AssistantMessage answer={answer} onOpenSource={vi.fn()} activeSource={null} />);
    const open = screen.getByRole("button", { name: "Open related figure: Mars, page 1" });
    const figure = open.closest("figure")!;
    expect(figure.textContent).toContain("p. 1 · related, not examined");
    expect(figure.querySelector(".source-chip__n")).toBeNull();
    expect(screen.getByText("+1 searched")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Open source 3/ })).toBeNull();
    expect(screen.queryByText(/picture examined/)).toBeNull();
  });
});

const retrieval = (change: Partial<Retrieval> = {}): Retrieval => ({
  mode: "specialized", chosen: null, visual_model: "embeddinggemma-2:740m", active_text_model: "nomic-embed-text:latest",
  active_visual_model: "embeddinggemma-2:740m", pixel_search: true, unasked_pictures: true, switching: false,
  figures: { total: 8, indexed: 8, failed: 0, documents_pending: 0 }, problem: null, ...change,
});

describe("what Settings says search can do", () => {
  const nomic = "nomic-embed-text:latest";
  it("distinguishes pixel search from captions, and a finished index from a partial or replacing one", () => {
    expect(describeSearch(retrieval(), nomic)).toBe("Pictures are found by what they show: 8 of 8 pictures indexed.");
    expect(describeSearch(retrieval({ visual_model: null, pixel_search: false }), nomic)).toContain("captions");
    // Just switched to text only, before the old picture index is retired: the choice is what is described.
    expect(describeSearch(retrieval({ visual_model: null }), nomic)).toContain("captions");
    expect(describeSearch(retrieval({ figures: { total: 8, indexed: 3, failed: 0, documents_pending: 1 } }), nomic))
      .toContain("3 of 8 pictures so far, 1 document to go");
    expect(describeSearch(retrieval({ switching: true }), nomic)).toContain("keeps using the current one");
    expect(describeSearch(retrieval(), "embeddinggemma-2:740m")).toContain("keeps using the current one");
    expect(describeSearch(retrieval({ problem: "The picture model could not match test pictures." }), nomic))
      .toContain("The index in use stays as it is.");
    expect(describeSearch(retrieval({ unasked_pictures: false }), nomic)).toContain("only when you ask");
    expect(describeSearch(retrieval({ figures: { total: 8, indexed: 7, failed: 1, documents_pending: 0 } }), nomic))
      .toContain("1 picture could not be read.");
  });

  const model = (name: string, change: Partial<SearchModel> = {}): SearchModel => ({
    name, size_bytes: 1, parameter_size: "1B", text: true, pictures: false, multimodal: false, experimental: false, ...change,
  });
  const settings = { embedding_model: nomic, retrieval_mode: null, visual_model: null } as Settings;

  it("offers only what the installed models support", () => {
    render(<SearchSection status={status({ search_models: [model(nomic)], retrieval: retrieval({ mode: "text", visual_model: null, pixel_search: false }) })}
      settings={settings} indexed={0} disabled={false} onSave={vi.fn()} onRefresh={vi.fn()} />);
    expect((screen.getByRole("radio", { name: "One model" }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("radio", { name: "Two models" }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("radio", { name: "Text only" }) as HTMLInputElement).checked).toBe(true);
    expect(screen.queryByText("Picture model")).toBeNull();
  });

  it("confirms before a change that re-indexes the text, and saves one that does not at once", async () => {
    const save = vi.fn();
    const multi = model("embeddinggemma-2:740m", { pictures: true, multimodal: true });
    render(<SearchSection status={status({ search_models: [model(nomic), multi], retrieval: retrieval() })} settings={settings}
      indexed={2} disabled={false} onSave={save} onRefresh={vi.fn()} />);
    await userEvent.click(screen.getByRole("radio", { name: "Text only" }));
    expect(save).toHaveBeenLastCalledWith({ retrieval_mode: "text" });
    save.mockClear();
    await userEvent.click(screen.getByRole("radio", { name: "One model" }));
    expect(save).not.toHaveBeenCalled();
    expect(screen.getByText(/Search keeps using the current index until the new one is complete/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Change and re-index" }));
    expect(save).toHaveBeenCalledWith({ retrieval_mode: "unified", embedding_model: "embeddinggemma-2:740m" });
  });

  it("can restore Automatic after choosing a manual search method", async () => {
    const save = vi.fn();
    render(<SearchSection status={status({ search_models: [model(nomic)], retrieval: retrieval({ mode: "text" }) })}
      settings={{ ...settings, retrieval_mode: "text" }} indexed={2} disabled={false} onSave={save} onRefresh={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Use Automatic" }));
    expect(save).toHaveBeenCalledWith({ retrieval_mode: null });
  });
});
