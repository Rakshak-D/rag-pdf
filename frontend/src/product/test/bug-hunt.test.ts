import { describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import type { Quote } from "../api/types";
import { draftDocumentIds, getDraft, mergeText, restoreDraft, setDraft } from "../chat/drafts";
import { mergeAsked, withoutDocuments, withoutSelections } from "../collect/asked";
import { reconcileEvidence } from "../collect/availability";
import { collect, currentCollection } from "../collect/store";

// docs/product/BUG-HUNT.md, BH-04 and BH-08: who owns pending evidence.
const figure = (document: string, left: number): Quote =>
  ({ document_id: document, page: 1, text: "", rects: [[left, 10, left + 100, 110]], kind: "figure" });
const passage = (document: string, text: string): Quote => ({ document_id: document, page: 2, text, rects: [] });

describe("BH-04: sending takes only what was sent", () => {
  it("removes the dispatched selections and keeps what was added since", () => {
    const staged = mergeAsked(figure("a", 10), figure("a", 300));
    const added = mergeAsked(staged, passage("b", "kept"));
    expect(withoutSelections(added, staged)).toEqual(passage("b", "kept"));
    expect(withoutSelections(passage("b", "kept"), staged)).toEqual(passage("b", "kept"));
    expect(withoutSelections(staged, staged)).toBeNull();
  });

  it("gives a refused question back once, in front of what was typed meanwhile", () => {
    setDraft("c1", { text: "typed meanwhile", quote: figure("a", 300) });
    restoreDraft({ key: "c1", text: "Compare these figures.", quote: mergeAsked(figure("a", 10), figure("a", 300)) });
    const draft = getDraft("c1");
    expect(draft.text).toBe("Compare these figures.\n\ntyped meanwhile");
    expect(draft.quote?.kind === "set" ? draft.quote.items : []).toHaveLength(2); // the shared figure only once
    expect(mergeText(draft.text, "Compare these figures.")).toBe(draft.text);
    setDraft("c1", { text: "", quote: null });
  });

  it("returns an attachment to the screen that holds it", () => {
    restoreDraft({ key: "c2", quoteKey: "reader:a", text: "Explain this figure.", quote: figure("a", 10) });
    expect(getDraft("reader:a").quote).toEqual(figure("a", 10));
    expect(getDraft("c2")).toMatchObject({ text: "Explain this figure.", quote: null });
    setDraft("reader:a", { quote: null });
    setDraft("c2", { text: "" });
  });
});

describe("BH-08: pending evidence follows the library", () => {
  it("keeps the valid items of a mixed attachment", () => {
    const mixed = mergeAsked(figure("gone", 10), passage("kept", "still here"));
    expect(withoutDocuments(mixed, new Set(["gone"]))).toEqual(passage("kept", "still here"));
    expect(withoutDocuments(figure("gone", 10), new Set(["gone"]))).toBeNull();
  });

  it("drops only what the server confirms is gone, from the collection and every draft", async () => {
    window.sessionStorage.clear();
    expect(collect(figure("deleted-1", 10), "Old report")).toBeNull();
    expect(collect(passage("fresh-upload", "words"), "New report")).toBeNull();
    setDraft("new", { text: "kept text", documents: ["deleted-1", "fresh-upload"], quote: figure("deleted-1", 10) });
    const lookup = vi.spyOn(api, "document").mockImplementation(async (id: string) => {
      if (id === "deleted-1") throw new ApiError("document_not_found", "Gone.", 404);
      return { id } as never; // simply missing from an older list
    });
    const counts: number[] = [];
    await reconcileEvidence(new Set(), (count) => counts.push(count));
    expect(counts).toEqual([1]);
    expect(currentCollection().map((item) => item.document_id)).toEqual(["fresh-upload"]);
    expect(getDraft("new")).toMatchObject({ text: "kept text", documents: ["fresh-upload"], quote: null });
    expect(draftDocumentIds()).toEqual(["fresh-upload"]);
    lookup.mockRestore();
  });

  it("keeps everything when the library cannot be asked", async () => {
    setDraft("offline", { quote: figure("unreachable", 10) });
    const lookup = vi.spyOn(api, "document").mockRejectedValue(new TypeError("offline"));
    await reconcileEvidence(new Set(), () => { throw new Error("nothing may be removed"); });
    expect(getDraft("offline").quote).toEqual(figure("unreachable", 10));
    lookup.mockRestore();
    setDraft("offline", { quote: null });
  });
});
