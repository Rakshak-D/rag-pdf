import { expect, test, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";

// Selecting text with the mouse in the reader (regression: dragging into the empty space between
// spans used to extend the selection to most of the page). Uses the tracked two-column NASA sheet.
const mars = fileURLToPath(new URL("../../../data/pdf/mars-science-laboratory.pdf", import.meta.url));

type Box = { x: number; y: number; w: number; h: number; text: string };

async function spans(page: Page): Promise<Box[]> {
  return page.evaluate(() => [...document.querySelectorAll('.pdf-page[data-page="1"] .textLayer span')]
    .filter((span) => span.textContent?.trim())
    .map((span) => { const r = span.getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height, text: span.textContent ?? "" }; }));
}

function find(boxes: Box[], needle: string): Box {
  const box = boxes.find((item) => item.text.includes(needle));
  if (!box) throw new Error(`no span with ${needle}`);
  return box;
}

/** Drag from one point to another and return the selected text (whitespace collapsed). */
async function drag(page: Page, from: { x: number; y: number }, to: { x: number; y: number }): Promise<string> {
  await page.evaluate(() => window.getSelection()?.removeAllRanges());
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to.x, to.y, { steps: 14 });
  await page.mouse.up();
  await page.waitForTimeout(120);
  return page.evaluate(() => (window.getSelection()?.toString() ?? "").replace(/\s+/g, " ").trim());
}

async function openReader(page: Page) {
  await page.addInitScript(() => { try { window.localStorage.setItem("rag-pdf.reader.panel", "closed"); } catch { /* preference only */ } });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto("/library");
  if (!(await page.locator(".doc-card", { hasText: "Mars science laboratory" }).count())) {
    await page.locator("input[type=file]").first().setInputFiles(mars);
  }
  const card = page.locator(".doc-card", { hasText: "Mars science laboratory" });
  await expect(card).toHaveAttribute("data-state", "ready", { timeout: 60_000 });
  await card.getByRole("link", { name: /Mars science laboratory/ }).click();
  await expect(page.locator('.pdf-page[data-page="1"] .textLayer span').nth(5)).toBeAttached({ timeout: 20_000 });
  await page.waitForTimeout(600);
}

test("mouse selection in the reader stays where the pointer is", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await openReader(page);
  let boxes = await spans(page);
  const first = find(boxes, "Mars Science Laboratory mission");
  const end = find(boxes, "from the ground");
  const next = find(boxes, "Curiosity carries");
  const column2 = find(boxes, "The Mars Science Laboratory spacecraft");
  const start = { x: first.x + 2, y: first.y + first.h / 2 };

  // A single word.
  expect(await drag(page, start, { x: first.x + 38, y: first.y + first.h / 2 })).toMatch(/^NAS/);
  expect((await drag(page, start, { x: first.x + 38, y: first.y + first.h / 2 })).length).toBeLessThan(8);

  // Released in the gap between two paragraphs: the first paragraph only, never the rest of the page.
  const gap = await drag(page, start, { x: end.x + 60, y: (end.y + end.h + next.y) / 2 });
  expect(gap).toMatch(/^NASA/);
  expect(gap).not.toContain("Curiosity carries");
  expect(gap).not.toContain("Mission Overview");

  // Released past the end of a line: up to the end of that line.
  const lineEnd = await drag(page, start, { x: end.x + end.w + 50, y: end.y + end.h / 2 });
  expect(lineEnd.endsWith("from the ground.")).toBe(true);
  expect(lineEnd).not.toContain("Curiosity carries");

  // In the second column, released in the gap under a line: stays in that column.
  const lines2 = boxes.filter((box) => Math.abs(box.x - column2.x) < 4 && box.y > column2.y && box.y < column2.y + 140);
  const last2 = lines2[lines2.length - 1]!;
  const inColumn2 = await drag(page, { x: column2.x + 2, y: column2.y + column2.h / 2 }, { x: last2.x + 60, y: last2.y + last2.h + 3 });
  expect(inColumn2.startsWith("The Mars Science Laboratory spacecraft")).toBe(true);
  expect(inColumn2).not.toContain("NASA’s Mars");
  expect(inColumn2).not.toContain("scientists from around");

  // A selection still makes a highlight, and a highlight under the text does not disturb the next selection.
  await drag(page, start, { x: end.x + end.w + 50, y: end.y + end.h / 2 });
  await page.getByRole("button", { name: "Highlight green" }).click();
  await expect(page.locator(".pdf-mark--green").first()).toBeVisible();
  const overHighlight = await drag(page, start, { x: first.x + 38, y: first.y + first.h / 2 });
  expect(overHighlight.length).toBeLessThan(8);

  // Ask from a selection puts exactly that passage in the composer.
  await drag(page, start, { x: end.x + end.w + 50, y: end.y + end.h / 2 });
  await page.getByRole("toolbar", { name: "Selected text" }).getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.locator(".composer__quote-text")).toContainText("from the ground.");
  await expect(page.locator(".composer__quote-text")).not.toContainText("Curiosity carries");
  await page.getByRole("button", { name: "Close panel" }).click();

  // Zoomed in, and in the dark theme, the same.
  await page.getByRole("button", { name: "Zoom in" }).click();
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(page.locator('.pdf-page[data-page="1"] .textLayer span').nth(5)).toBeAttached();
  await page.waitForTimeout(900);
  // A page wider than the view can be scrolled to its left edge (it used to overflow off the left, out of reach).
  const edges = await page.locator(".pdf-view").evaluate((view) => {
    view.scrollLeft = 0;
    const pdfPage = view.querySelector('.pdf-page[data-page="1"]')!.getBoundingClientRect();
    return { page: pdfPage.left, view: view.getBoundingClientRect().left, wider: pdfPage.width > view.clientWidth };
  });
  if (edges.wider) expect(edges.page).toBeGreaterThanOrEqual(edges.view);
  boxes = await spans(page);
  // Bring the paragraph on screen: a pointer cannot drag to a line below the window.
  const top = find(boxes, "Mars Science Laboratory mission").y;
  await page.locator(".pdf-view").evaluate((element, delta) => { element.scrollTop += delta; }, top - 160);
  await page.waitForTimeout(400);
  boxes = await spans(page);
  const zFirst = find(boxes, "Mars Science Laboratory mission");
  const zEnd = find(boxes, "from the ground");
  expect(zEnd.y + zEnd.h).toBeLessThan(1000);
  // Wider than the view at this zoom, the line's start can sit under the outline: start mid-line.
  const zoomed = await drag(page, { x: zFirst.x + zFirst.w * 0.6, y: zFirst.y + zFirst.h / 2 }, { x: zEnd.x + zEnd.w + 50, y: zEnd.y + zEnd.h / 2 });
  expect(zoomed.endsWith("from the ground.")).toBe(true);
  expect(zoomed).not.toContain("Curiosity carries");
  expect(zoomed).not.toContain("Laboratory/Curiosity");

  // The cover is only spread over the layer while selecting.
  await page.mouse.click(4, 500);
  await expect(page.locator(".textLayer.selecting")).toHaveCount(0);
  expect(errors).toEqual([]);
});

for (const zoom of [80, 100, 125, 150, 200]) {
  test(`commits the released text endpoint at ${zoom}% with a delayed frame`, async ({ page }) => {
    await openReader(page);
    await page.getByRole("button", { name: "Fit to width" }).click();
    const steps = [80, 100, 125, 150, 200].indexOf(zoom) - 1;
    for (let step = 0; step < Math.abs(steps); step += 1) {
      await page.getByRole("button", { name: steps < 0 ? "Zoom out" : "Zoom in" }).click();
    }
    await expect(page.getByRole("button", { name: "Fit to width" })).toHaveText(`${zoom}%`);
    await page.waitForTimeout(800);
    const first = find(await spans(page), "Mars Science Laboratory mission");
    await page.locator(".pdf-view").evaluate((view, top) => { view.scrollTop += top - 175; }, first.y);
    const boxes = await spans(page);
    const start = find(boxes, "Mars Science Laboratory mission");
    const end = find(boxes, "from the ground");
    await page.evaluate(() => {
      const schedule = window.requestAnimationFrame.bind(window);
      window.requestAnimationFrame = (callback) => schedule((time) => window.setTimeout(() => callback(time), 200));
    });
    await page.mouse.move(start.x + start.w * 0.6, start.y + start.h / 2);
    await page.mouse.down();
    await page.mouse.move(end.x + end.w / 2, end.y + end.h / 2);
    await page.mouse.move(end.x + end.w + 35, end.y + end.h / 2);
    await page.mouse.up();
    // The toolbar's committed text must correspond to release, before the delayed frame runs.
    await expect(page.getByRole("toolbar", { name: "Selected text" })).toBeVisible();
    await page.getByRole("toolbar", { name: "Selected text" }).getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.locator(".composer__quote-text")).toHaveText(/from the ground\.$/);
  });
}

test.describe("HiDPI rotated text selection", () => {
  test.use({ deviceScaleFactor: 2 });
  test("selects the text at the painted page coordinates", async ({ page }) => {
    await page.addInitScript(() => window.localStorage.setItem("rag-pdf.reader.panel", "closed"));
    await page.setViewportSize({ width: 1600, height: 1000 });
    const file = fileURLToPath(new URL("../fixtures/bookmarked.pdf", import.meta.url));
    await page.goto("/library");
    await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
    const card = page.locator(".doc-card:not(.doc-card--pending)", { hasText: /bookmarked/i });
    if (!(await card.count())) {
      await page.locator("input[type=file]").first().setInputFiles(file);
    }
    await expect(card).toHaveAttribute("data-state", "ready", { timeout: 60_000 });
    await card.getByRole("link", { name: /bookmarked/i }).click();
    await expect(page.locator('.pdf-page[data-page="1"] .textLayer span').first()).toBeAttached();
    await page.getByRole("button", { name: /Section 6\.1 heading/ }).click();
    await expect(page.getByRole("textbox", { name: "Page number" })).toHaveValue("6");
    const heading = page.locator('.pdf-page[data-page="6"] .textLayer span', { hasText: "Section 6.1 heading" }).first();
    await expect(heading).toBeAttached();
    await heading.scrollIntoViewIfNeeded();
    const rect = await heading.boundingBox();
    if (!rect) throw new Error("Rotated heading has no text bounds");
    expect(rect.height).toBeGreaterThan(rect.width);
    const x = rect.x + rect.width / 2;
    const selected = await drag(page, { x, y: rect.y + 2 }, { x, y: rect.y + rect.height - 2 });
    expect(selected).toContain("Section 6.1 heading");
  });
});
