import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ComparisonCell } from "../api/types";
import { cellKind } from "../compare/CompareScreen";
import { nextInterval } from "../study/StudyScreen";
import { AnimatedTitle } from "../ui/AnimatedTitle";
import { markEvidence, sentences } from "../ui/evidence";
import { Menu } from "../ui/Menu";
import { Select } from "../ui/Select";

const cell = (change: Partial<ComparisonCell>): ComparisonCell => ({
  document_id: "d", field: "f", status: "found", value: "v", verified: true, page: 1, quote: "q", rects: [], model: "m", reason: null, ...change,
});

describe("comparison cell states", () => {
  it("tells found, partial, unsupported, edited, missing and failed cells apart", () => {
    expect(cellKind(undefined)).toBe("empty");
    expect(cellKind(cell({}))).toBe("check"); // Legacy verified flags never certify the value.
    expect(cellKind(cell({ verified: false, reason: "extracted" }))).toBe("found");
    expect(cellKind(cell({ verified: false, reason: "partial" }))).toBe("check");
    expect(cellKind(cell({ verified: false }))).toBe("check"); // cells filled before reasons existed
    expect(cellKind(cell({ verified: false, reason: "unsupported" }))).toBe("unsupported");
    expect(cellKind(cell({ reason: "manual" }))).toBe("edited");
    expect(cellKind(cell({ status: "not_found", reason: "not_stated" }))).toBe("missing");
    expect(cellKind(cell({ status: "failed", reason: "model_error" }))).toBe("failed");
  });
});

describe("review intervals shown on the grade buttons", () => {
  it("match the server's Leitner schedule", () => {
    expect(nextInterval(0, "again")).toBe("10 min");
    expect(nextInterval(0, "hard")).toBe("12 h");
    expect(nextInterval(0, "good")).toBe("1 day");
    expect(nextInterval(0, "easy")).toBe("2 days");
    expect(nextInterval(3, "good")).toBe("8 days");
    expect(nextInterval(7, "easy")).toBe("64 days");
  });
});

describe("evidence marks", () => {
  it("splits sentences without breaking at abbreviations", () => {
    expect(sentences("It launched on Nov. 26, 2011. Dr. Ortiz led it. Power came from the U.S. Department of Energy.")).toEqual(
      ["It launched on Nov. 26, 2011. ", "Dr. Ortiz led it. ", "Power came from the U.S. Department of Energy."]);
  });
  it("marks the sentence that carries a value, or nothing when none does", () => {
    render(<p>{markEvidence("The rover landed. It launched on Nov. 26, 2011. It drilled.", "Nov. 26, 2011")}</p>);
    expect(document.querySelector("mark")?.textContent).toBe("It launched on Nov. 26, 2011. ");
    render(<p data-testid="none">{markEvidence("The rover landed.", "Fusion")}</p>);
    expect(screen.getByTestId("none").querySelector("mark")).toBeNull();
    render(<p data-testid="focus">{markEvidence("The rover landed. It launched in 2011. It drilled.", "2011", true)}</p>);
    expect(screen.getByTestId("focus").textContent).toBe("… It launched in 2011. …");
  });
});

describe("animated titles", () => {
  it("shows the first title plainly and writes in a changed one, keeping its accessible name", () => {
    const { rerender, container } = render(<AnimatedTitle text="What powers the rover" />);
    expect(container.querySelector(".retitle")).toBeNull();
    rerender(<AnimatedTitle text="Rover power" />);
    expect(container.querySelector(".retitle")).toHaveAttribute("aria-label", "Rover power");
    expect(container.querySelectorAll(".retitle__text > span")).toHaveLength("Rover power".length);
  });
});

describe("one floating-surface system", () => {
  it("opens a menu with the keyboard, moves by typing, and returns focus on Escape", async () => {
    const onExport = vi.fn();
    render(<Menu label="Options" items={[{ label: "Rename", onSelect: vi.fn() }, { label: "Export", onSelect: onExport }, { label: "Delete", danger: true, onSelect: vi.fn() }]} />);
    const trigger = screen.getByRole("button", { name: "Options" });
    trigger.focus();
    await userEvent.keyboard("{ArrowDown}");
    const menu = await screen.findByRole("menu", { name: "Options" });
    expect(within(menu).getByRole("menuitem", { name: "Rename" })).toHaveFocus();
    await userEvent.keyboard("e");
    expect(within(menu).getByRole("menuitem", { name: "Export" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
    await userEvent.click(trigger);
    await userEvent.click(screen.getByRole("menuitem", { name: "Export" }));
    expect(onExport).toHaveBeenCalledOnce();
  });

  it("chooses from a select with arrows and Enter, and skips disabled options", async () => {
    const onChange = vi.fn();
    render(<Select label="Model memory" value={8192} onChange={onChange}
      options={[{ value: 4096, label: "4K" }, { value: 8192, label: "8K" }, { value: 16384, label: "16K", disabled: true }, { value: 32768, label: "32K" }]} />);
    const select = screen.getByRole("combobox", { name: "Model memory" });
    expect(select).toHaveTextContent("8K");
    await act(async () => { select.focus(); });
    await userEvent.keyboard("{ArrowDown}");
    const list = await screen.findByRole("listbox", { name: "Model memory" });
    expect(within(list).getByRole("option", { name: "8K" })).toHaveAttribute("aria-selected", "true");
    await userEvent.keyboard("{ArrowDown}{Enter}");
    expect(onChange).toHaveBeenCalledWith(32768);
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(select).toHaveFocus();
  });
});
