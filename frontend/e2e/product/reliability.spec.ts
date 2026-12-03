import { expect, test, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";

// Faults found in real use, reproduced with real pointer and navigation actions against the
// deterministic Ollama stand-in.
const mars = fileURLToPath(new URL("../../../data/pdf/mars-science-laboratory.pdf", import.meta.url));
const bookmarked = fileURLToPath(new URL("../fixtures/bookmarked.pdf", import.meta.url));
const headers = { "X-RAG-PDF": "1" };

async function documentId(page: Page, file: string, title: string): Promise<string> {
  await page.goto("/library");
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
  const find = async () => {
    const { documents } = await (await page.request.get("/api/documents", { headers })).json() as { documents: Array<{ id: string; title: string; status: string }> };
    return documents.find((item) => item.title.toLowerCase().includes(title));
  };
  if (!(await find())) await page.locator("input[type=file]").first().setInputFiles(file);
  await expect.poll(async () => (await find())?.status, { timeout: 60_000 }).toBe("ready");
  return (await find())?.id ?? "";
}

async function openReader(page: Page, id: string, panel = "closed") {
  await page.addInitScript((value) => { try { window.localStorage.setItem("rag-pdf.reader.panel", value); } catch { /* preference only */ } }, panel);
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto(`/documents/${id}`);
  await expect(page.locator('.pdf-page[data-page="1"] .textLayer span').first()).toBeAttached({ timeout: 20_000 });
}

test("a clicked picture stays put, and Ctrl-click collects and releases that same picture", async ({ page }) => {
  await openReader(page, await documentId(page, mars, "mars science"));
  const found = page.locator('.pdf-page[data-page="1"] .region-found', { has: page.getByRole("button", { name: /Curiosity touches down/ }) });
  await expect(found).toBeAttached({ timeout: 20_000 });
  const target = await found.boundingBox();
  if (!target) throw new Error("picture not found");
  const at = { x: target.x + target.width / 2, y: target.y + Math.min(target.height / 2, 120) };
  await page.mouse.click(at.x, at.y);
  const box = page.locator(".region-box");
  await expect(box).toBeVisible();
  await box.evaluate((element) => Promise.all(element.getAnimations().map((item) => item.finished)));
  await expect(page.locator(".region-box__handle")).toHaveCount(0);
  const before = await box.boundingBox();

  // A slip while clicking neither moves it nor starts selecting the text beside it.
  await page.mouse.move(at.x, at.y);
  await page.mouse.down();
  await page.mouse.move(at.x - 190, at.y + 14, { steps: 10 });
  await page.mouse.up();
  expect(await box.boundingBox()).toEqual(before);
  expect(await page.evaluate(() => window.getSelection()?.toString() ?? "")).toBe("");
  await page.mouse.click(at.x, at.y);
  expect(await box.boundingBox()).toEqual(before);

  const tray = page.getByRole("region", { name: "Collected selections" });
  const ctrlClick = async () => {
    await page.keyboard.down("Control");
    await page.mouse.click(at.x, at.y);
    await page.keyboard.up("Control");
  };
  await ctrlClick();
  await expect(tray.getByRole("button", { name: "Review 1 collected" })).toBeVisible();
  await expect(page.locator(".region-box__handle")).toHaveCount(0);
  await ctrlClick();
  await expect(tray).toHaveCount(0);

  // Adjusting is asked for, and finished.
  await page.mouse.click(at.x, at.y);
  const bar = page.getByRole("toolbar", { name: "Selected area" });
  await bar.getByRole("button", { name: "Adjust area" }).click();
  await expect(page.locator(".region-box__handle")).toHaveCount(8);
  await bar.getByRole("button", { name: "Done" }).click();
  await expect(page.locator(".region-box__handle")).toHaveCount(0);
});

test("outline entries, the page number and what is on screen agree, through zoom and an open panel", async ({ page }) => {
  const id = await documentId(page, bookmarked, "bookmarked");
  const { outline } = await (await page.request.get(`/api/documents/${id}/outline`, { headers })).json() as { outline: Array<{ title: string; page: number }> };
  expect(outline.length).toBeGreaterThan(15);
  await page.addInitScript(() => window.localStorage.setItem("rag-pdf.reader.outline", "open"));
  await openReader(page, id);
  const agrees = async (index: number) => {
    const entry = outline[index] as { title: string; page: number };
    await expect(page.locator("#page-input")).toHaveValue(String(entry.page));
    await expect(page.locator(".outline-item--current .outline-item__title")).toHaveText(entry.title);
    const onScreen = await page.evaluate((number) => {
      const view = document.querySelector(".pdf-view")?.getBoundingClientRect();
      const sheet = document.querySelector(`.pdf-page[data-page="${number}"]`)?.getBoundingClientRect();
      return Boolean(view && sheet && sheet.top < view.bottom - 20 && sheet.bottom > view.top + 20);
    }, entry.page);
    expect(onScreen).toBe(true);
  };
  for (const index of [outline.length - 3, 3, 9, 8, outline.length - 6, 1]) {
    await page.locator(".outline-item").nth(index).click();
    await agrees(index);
  }
  await page.locator(".outline-item").nth(10).click();
  await agrees(10);
  await page.getByRole("button", { name: "Zoom in" }).click();
  await page.waitForTimeout(900);
  await agrees(10);
  await page.getByRole("button", { name: "Ask", exact: true }).first().click();
  await page.waitForTimeout(900);
  await expect(page.locator("#page-input")).toHaveValue(String(outline[10]?.page));
  // No invisible tooltip makes the open panel scroll sideways.
  const overflow = await page.locator(".reader__panel").evaluate((panel) => [panel, ...panel.querySelectorAll("*")]
    .filter((element) => /(auto|scroll)/.test(getComputedStyle(element).overflowX) && element.scrollWidth > element.clientWidth + 1).length);
  expect(overflow).toBe(0);
});

test("a table keeps filling after the page is left, and says so", async ({ page }) => {
  const id = await documentId(page, mars, "mars science");
  const fields = ["Landing site", "Mission goals", "Rover instruments", "Launch date", "Power source", "Rock samples"];
  const table = await (await page.request.post("/api/comparisons", { headers, data: { title: "Keeps going", fields, document_ids: [id] } })).json() as { id: string };
  await page.goto(`/compare/${table.id}`);
  await page.getByRole("button", { name: "Fill table" }).click();
  await expect(page.getByRole("button", { name: "Cancel" })).toBeVisible();
  await page.getByRole("link", { name: /^Notebook/ }).click();
  await expect(page.getByRole("heading", { name: "Notebook" })).toBeVisible();
  await expect.poll(async () => {
    const current = await (await page.request.get(`/api/comparisons/${table.id}`, { headers })).json() as { cells: unknown[]; job: { status: string } };
    return `${current.job.status} ${current.cells.length}`;
  }, { timeout: 45_000 }).toBe(`completed ${fields.length}`);
  await page.goto(`/compare/${table.id}`);
  await expect(page.locator(".grid-cell__reading, .grid-cell__blank")).toHaveCount(0);
});

test("a question about pictures shows the document's figures, which open on their page", async ({ page }) => {
  const id = await documentId(page, mars, "mars science");
  const conversation = await (await page.request.post("/api/conversations", { headers, data: { document_ids: [id] } })).json() as { id: string };
  await page.goto(`/c/${conversation.id}`);
  await page.getByRole("textbox", { name: "Message" }).fill("Explain the landing with pictures from the document");
  await page.keyboard.press("Enter");
  const answer = page.locator(".message--assistant").last();
  await expect(answer).toHaveAttribute("aria-busy", "false", { timeout: 40_000 });
  const picture = answer.locator(".answer-figure img").first();
  await expect(picture).toBeVisible();
  await expect.poll(() => picture.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBeGreaterThan(100);
  await expect(answer).toContainText("examined");
  await answer.locator(".answer-figure__open").first().click();
  await expect(page.locator(".source-panel .pdf-page__highlight--figure")).toHaveCount(1);
});

test("practice never changes review dates; a due review does", async ({ page }) => {
  const created = await (await page.request.post("/api/cards", { headers, data: { deck_title: "Browser cards", front: "Where did it land?", back: "Gale Crater" } })).json() as { deck_id: string };
  const dates = async () => {
    const deck = await (await page.request.get(`/api/decks/${created.deck_id}`, { headers })).json() as { cards: Array<{ due_at: number; reviews: number }> };
    return JSON.stringify(deck.cards.map((card) => [card.due_at, card.reviews]));
  };
  const untouched = await dates();
  await page.goto(`/study/${created.deck_id}`);
  await page.getByRole("button", { name: "Practise", exact: true }).click();
  await expect(page.getByText("practice, review dates don’t change")).toBeVisible();
  await page.getByRole("button", { name: "Show answer" }).click();
  await page.getByRole("button", { name: /Got it/ }).click();
  await expect(page.getByRole("button", { name: "Done" })).toBeVisible();
  expect(await dates()).toBe(untouched);
  await page.getByRole("button", { name: "Done" }).click();
  await page.getByRole("button", { name: "Review 1 due" }).click();
  await page.getByRole("button", { name: "Show answer" }).click();
  await page.getByRole("button", { name: /^Good/ }).click();
  await expect(page.getByRole("button", { name: "Done" })).toBeVisible();
  expect(await dates()).not.toBe(untouched);
});
