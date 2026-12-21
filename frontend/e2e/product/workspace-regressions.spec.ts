import { expect, test, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";

// Browser regressions for docs/product/BUG-HUNT.md, against the production build and the
// deterministic Ollama stand-in. Each test is named for its ledger entry. The file sorts after the
// other specs: the server is shared, and some of them need a library nothing has been added to.
const mars = fileURLToPath(new URL("../../../data/pdf/mars-science-laboratory.pdf", import.meta.url));
const voyager = fileURLToPath(new URL("../../../data/pdf/Voyager Grand Tour PDF.pdf", import.meta.url));
const MARS = /Mars science laboratory/;
const VOYAGER = /voyager/i;

async function openReader(page: Page, path = mars, title: RegExp = MARS, panel = "closed") {
  await page.addInitScript((value) => { try { window.localStorage.setItem("rag-pdf.reader.panel", value); } catch { /* preference only */ } }, panel);
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto("/library");
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
  await page.waitForTimeout(500);
  const card = page.locator(".doc-card", { hasText: title });
  if (!(await card.count())) await page.locator("input[type=file]").first().setInputFiles(path);
  await expect(card).toHaveAttribute("data-state", "ready", { timeout: 60_000 });
  await card.getByRole("link", { name: title }).first().click();
  await expect(page.locator('.pdf-page[data-page="1"] .textLayer span').nth(3)).toBeAttached({ timeout: 20_000 });
}

/** Draw an area on page 1 and collect it. */
async function collectArea(page: Page, left: number) {
  const paper = await page.locator('.pdf-page[data-page="1"]').boundingBox();
  if (!paper) throw new Error("No page");
  await page.getByRole("button", { name: "Select an area" }).click();
  await page.mouse.move(paper.x + left, paper.y + 80);
  await page.mouse.down();
  await page.mouse.move(paper.x + left + 140, paper.y + 175, { steps: 8 });
  await page.mouse.up();
  await page.getByRole("toolbar", { name: "Selected area" }).getByRole("button", { name: "Add to collection" }).click();
}

const tray = (page: Page) => page.getByRole("region", { name: "Collected selections" });
/** The latest answer is complete and nothing is being written (the panel may already hold earlier answers). */
async function answered(page: Page) {
  await expect(page.getByRole("button", { name: "Stop answering" })).toHaveCount(0, { timeout: 30_000 });
  await expect(page.locator(".message--assistant").last()).toHaveAttribute("aria-busy", "false", { timeout: 30_000 });
}
const attachedPictures = (page: Page) => page.locator(".composer .evidence-item--figure, .composer__quote--figure");
const lastQuestion = (page: Page) => page.locator(".message--user").last();
const message = (page: Page) => page.getByRole("textbox", { name: "Message" });
const toast = (page: Page, text: RegExp) => page.locator(".toast", { hasText: text });

test.describe.configure({ mode: "serial" });

test("BH-04: a quick Compare in the reader sends its pictures once", async ({ page }) => {
  await openReader(page);
  await collectArea(page, 70);
  await collectArea(page, 330);
  await tray(page).getByRole("button", { name: "Compare" }).click();
  await expect(lastQuestion(page)).toContainText("Compare these figures.");
  await expect(lastQuestion(page).locator(".evidence-item--figure")).toHaveCount(2);
  await answered(page);
  await expect(attachedPictures(page)).toHaveCount(0);
  await expect(tray(page)).toHaveCount(0);
  await message(page).fill("What is the mission?");
  await message(page).press("Enter");
  await answered(page);
  await expect(lastQuestion(page)).toContainText("What is the mission?");
  await expect(lastQuestion(page).locator(".evidence-item--figure, .message__quote img")).toHaveCount(0);
});

test("BH-04: a quick Compare in full chat sends its pictures once", async ({ page }) => {
  await openReader(page);
  await collectArea(page, 70);
  await collectArea(page, 330);
  await page.getByRole("button", { name: "New chat" }).click();
  await tray(page).getByRole("button", { name: "Compare" }).click();
  await expect(lastQuestion(page)).toContainText("Compare these figures.");
  await expect(lastQuestion(page).locator(".evidence-item--figure")).toHaveCount(2);
  await answered(page);
  await expect(attachedPictures(page)).toHaveCount(0);
  await message(page).fill("And in one line?");
  await message(page).press("Enter");
  await expect(lastQuestion(page)).toContainText("And in one line?");
  await answered(page);
  await expect(lastQuestion(page).locator(".evidence-item--figure, .message__quote img")).toHaveCount(0);
});

test("BH-04: a rejected quick question leaves one draft, keeping what was attached meanwhile", async ({ page }) => {
  await openReader(page);
  await collectArea(page, 70);
  await collectArea(page, 330);
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/conversations/*/messages", async (route) => {
    await held;
    await route.fulfill({ status: 400, contentType: "application/json", body: JSON.stringify({ error: { code: "refused", message: "Refused for this test." } }) });
  });
  await tray(page).getByRole("button", { name: "Compare" }).click();
  // While it is on its way, more evidence is collected and staged for the next question.
  await expect(tray(page)).toHaveCount(0);
  await collectArea(page, 200);
  await tray(page).getByRole("button", { name: "Ask", exact: true }).click();
  await expect(attachedPictures(page)).toHaveCount(1);
  release();
  await expect(toast(page, /Refused for this test/)).toBeVisible();
  await expect(attachedPictures(page)).toHaveCount(3); // the two that were refused and the one added since
  await expect(message(page)).toHaveValue("Compare these figures.");
  await expect(tray(page)).toHaveCount(0); // in one place only
  await page.unroute("**/api/conversations/*/messages");
  await message(page).press("Enter");
  await expect(lastQuestion(page).locator(".evidence-item--figure")).toHaveCount(3);
  await answered(page);
  await expect(attachedPictures(page)).toHaveCount(0);
});

test("BH-04: Explain while an answer is being written waits in the message box instead of vanishing", async ({ page }) => {
  await openReader(page);
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/conversations/*/messages", async (route) => { await held; await route.continue(); });
  await collectArea(page, 70);
  await tray(page).getByRole("button", { name: "Ask", exact: true }).click();
  await message(page).fill("What is shown?");
  await message(page).press("Enter");
  await expect(page.getByRole("button", { name: "Stop answering" })).toBeVisible();
  const figure = page.locator('.pdf-page[data-page="1"] .region-found').first();
  const box = await figure.boundingBox();
  if (!box) throw new Error("No figure");
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await page.getByRole("toolbar", { name: "Selected area" }).getByRole("button", { name: "Explain", exact: true }).click();
  await expect(toast(page, /Your question is in the message box/)).toBeVisible();
  await expect(message(page)).toHaveValue("Explain this figure.");
  await expect(attachedPictures(page)).toHaveCount(1);
  release();
  await answered(page);
  await expect(attachedPictures(page)).toHaveCount(1); // still waiting to be sent, once
});

test("BH-05: the citation outline can be dismissed, and nothing saved goes with it", async ({ page }) => {
  await openReader(page);
  const found = page.locator('.pdf-page[data-page="1"] .region-found').first();
  await expect(found).toBeAttached();
  const box = await found.boundingBox();
  if (!box) throw new Error("No figure");
  const middle = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  const bar = page.getByRole("toolbar", { name: "Selected area" });
  // A saved mark and a collected selection on the same figure.
  await page.mouse.click(middle.x, middle.y);
  await bar.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByRole("menu").getByText("Save to Notebook, pink").click();
  const saved = page.locator(".pdf-mark--figure.pdf-mark--pink");
  await expect(saved).toHaveCount(1);
  await page.keyboard.down("Control");
  await page.mouse.click(middle.x, middle.y);
  await page.keyboard.up("Control");
  const collected = page.locator('.pdf-page[data-page="1"] .pdf-collected__n');
  await expect(collected).toHaveCount(1);
  await page.mouse.click(middle.x, middle.y);
  await bar.getByRole("button", { name: "Explain", exact: true }).click();
  await answered(page);
  const cite = page.locator(".message--assistant").last().locator(".source-chip", { hasText: "Figure" });
  const focus = page.locator(".pdf-page__highlight--figure");
  const kept = async () => { await expect(saved).toHaveCount(1); await expect(collected).toHaveCount(1); };

  await cite.click();
  await expect(focus).toHaveCount(1);
  await cite.click(); // the same citation again
  await expect(focus).toHaveCount(0);
  await expect(cite).not.toHaveAttribute("aria-pressed", "true");
  await kept();

  await cite.click();
  await expect(focus).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(focus).toHaveCount(0);
  await kept();

  await cite.click();
  await expect(focus).toHaveCount(1);
  // A plain click on blank paper: near the right edge, at a height that is on screen now.
  const sheet = await page.locator('.pdf-page[data-page="1"]').boundingBox();
  const view = await page.locator(".document__pdf").boundingBox();
  if (!sheet || !view) throw new Error("No page");
  await page.mouse.click(sheet.x + sheet.width - 25, Math.max(sheet.y, view.y) + 24);
  await expect(focus).toHaveCount(0);
  await kept();

  await cite.click();
  await page.getByRole("button", { name: "Conversations about this document" }).click();
  await page.getByRole("menuitem", { name: "New conversation" }).click();
  await expect(focus).toHaveCount(0);
  await kept();
});

test("BH-05: an outline carried to another screen stays dismissed after a reload", async ({ page }) => {
  await openReader(page);
  // Arrive the way Chat opens a citation: with the highlight in the navigation state.
  await page.evaluate(() => {
    window.history.replaceState({ usr: { highlight: { page: 1, rects: [[60, 60, 260, 200]], figure: true } }, key: "cited", idx: 0 }, "");
  });
  await page.reload();
  const focus = page.locator(".pdf-page__highlight--figure");
  await expect(focus).toHaveCount(1, { timeout: 20_000 });
  await page.keyboard.press("Escape");
  await expect(focus).toHaveCount(0);
  await page.reload();
  await expect(page.locator('.pdf-page[data-page="1"] .textLayer span').nth(3)).toBeAttached({ timeout: 20_000 });
  await expect(focus).toHaveCount(0);
});

test("BH-01: a refused or stopped replacement leaves the answer, and gives the edit back", async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.goto("/");
  await message(page).fill("Name one planet.");
  await message(page).press("Enter");
  await expect(page.locator(".message--assistant").last()).toContainText("This is a general answer.", { timeout: 30_000 });
  await answered(page);
  await expect(page.getByRole("button", { name: "Regenerate answer" })).toBeVisible(); // the stored answer is shown
  const answerText = await page.locator(".message--assistant").last().innerText();

  await page.route("**/messages/*/edit", (route) => route.fulfill({ status: 400, contentType: "application/json",
    body: JSON.stringify({ error: { code: "question_invalid", message: "Questions can be up to 8000 characters." } }) }));
  await lastQuestion(page).hover();
  await lastQuestion(page).getByRole("button", { name: "Edit question" }).click();
  await page.getByRole("textbox", { name: "Edit question" }).fill("Name two planets.");
  await page.getByRole("textbox", { name: "Edit question" }).press("Enter");
  await expect(toast(page, /Your previous answer is unchanged/)).toBeVisible();
  await expect(page.locator(".message--assistant")).toHaveCount(1);
  expect(await page.locator(".message--assistant").last().innerText()).toBe(answerText);
  await expect(lastQuestion(page)).toContainText("Name one planet.");
  await expect(message(page)).toHaveValue("Name two planets.");
  await expect(page.getByText("Editing your last question.")).toBeVisible();
  await page.unroute("**/messages/*/edit");

  // The returned text is still an edit: sending it replaces the exchange, once.
  await message(page).press("Enter");
  await answered(page);
  await expect(page.locator(".message--user")).toHaveCount(1);
  await expect(lastQuestion(page)).toContainText("Name two planets.");
  await expect(page.locator(".message--assistant")).toHaveCount(1);

  // Stop while a regeneration is still on its way.
  await page.route("**/api/conversations/*/retry", async () => { /* never answered */ });
  await page.getByRole("button", { name: "Regenerate answer" }).click();
  await page.getByRole("button", { name: "Stop answering" }).click();
  await expect(toast(page, /Stopped\. Your previous answer is unchanged/)).toBeVisible();
  await expect(page.locator(".message--assistant")).toHaveCount(1);
  await page.reload();
  await expect(page.locator(".message--user")).toHaveCount(1);
});

test("BH-08: removing a document drops its pending evidence and nothing else", async ({ page }) => {
  await openReader(page, voyager, VOYAGER);
  await collectArea(page, 70);
  await openReader(page);
  await collectArea(page, 70);
  await expect(tray(page).getByRole("button", { name: "Review 2 collected" })).toBeVisible();

  // A message about the Voyager figure, so history refers to the document that will go.
  await page.getByRole("button", { name: "New chat" }).click();
  await tray(page).getByRole("button", { name: "Compare" }).click();
  await answered(page);
  const chat = page.url();

  // Pending evidence: one staged in a new chat's message box, plus two collected.
  await openReader(page, voyager, VOYAGER);
  await collectArea(page, 330);
  await page.getByRole("button", { name: "New chat" }).click();
  await tray(page).getByRole("button", { name: "Ask", exact: true }).click();
  await expect(attachedPictures(page)).toHaveCount(1);
  await message(page).fill("What is here?");
  await openReader(page, voyager, VOYAGER);
  await collectArea(page, 70);
  await openReader(page);
  await collectArea(page, 330);
  await expect(tray(page).getByRole("button", { name: "Review 2 collected" })).toBeVisible();

  await page.getByRole("link", { name: /Library/ }).first().click();
  const card = page.locator(".doc-card", { hasText: VOYAGER });
  await card.getByRole("button", { name: /Options for/ }).click();
  await page.getByRole("menuitem", { name: "Remove from library" }).click();
  await page.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(card).toHaveCount(0);
  await expect(toast(page, /Removed 1 collected selection/)).toBeVisible();

  await page.getByRole("button", { name: "New chat" }).click();
  await expect(tray(page).getByRole("button", { name: "Review 1 collected" })).toBeVisible();
  await tray(page).getByRole("button", { name: "Ask", exact: true }).click();
  await expect(attachedPictures(page)).toHaveCount(1);
  await message(page).fill("What is on this one?");
  await message(page).press("Enter");
  await expect(lastQuestion(page)).toContainText("What is on this one?");
  await answered(page);
  await expect(lastQuestion(page).locator(".message__quote img")).toHaveCount(1);

  // History still says which document it was.
  await page.goto(chat);
  await expect(lastQuestion(page)).toContainText(/voyager.*\(removed\)/i);
});

test("BH-08: evidence restored after a reload is checked against the library", async ({ page }) => {
  await openReader(page);
  await page.evaluate(() => window.sessionStorage.setItem("rag-pdf.collection", JSON.stringify([
    { key: "gone", title: "A removed report", document_id: "0123456789abcdef01234567", page: 1, text: "", rects: [[10, 10, 100, 100]], kind: "figure" },
  ])));
  await page.goto("/");
  await expect(toast(page, /Removed 1 collected selection/)).toBeVisible();
  await expect(tray(page)).toHaveCount(0);
  await message(page).fill("Name one planet.");
  await message(page).press("Enter");
  await answered(page);
});

test("BH-03: a value you edited is replaced only after you say so", async ({ page }) => {
  await openReader(page);
  const document = page.url().match(/documents\/([0-9a-f]+)/)?.[1] ?? "";
  const created = await page.request.post("/api/comparisons", { headers: { "X-RAG-PDF": "1" },
    data: { document_ids: [document], fields: ["Rover", "Landing"], title: "Edited values" } });
  const table = (await created.json()) as { id: string };
  await page.goto(`/compare/${table.id}`);
  await page.getByRole("button", { name: "Fill table" }).click();
  const cell = page.getByRole("button", { name: /^Rover for / });
  await expect(cell).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Cancel", exact: true })).toHaveCount(0, { timeout: 30_000 });
  await cell.click();
  const inspector = page.locator(".inspector");
  await inspector.getByRole("textbox", { name: "Value" }).fill("Curiosity, my wording");
  await inspector.getByRole("button", { name: "Save value" }).click();
  await expect(cell).toContainText("Curiosity, my wording");

  await inspector.getByRole("button", { name: "Look up again" }).click();
  const ask = page.getByRole("dialog", { name: "Replace your value?" });
  await expect(ask).toBeVisible();
  await ask.getByRole("button", { name: "Cancel" }).click();
  await expect(cell).toContainText("Curiosity, my wording");

  await page.getByRole("button", { name: "Table options" }).click();
  await page.getByRole("menuitem", { name: "Fill again from scratch" }).click();
  await expect(toast(page, /Your edited value is kept/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Cancel", exact: true })).toHaveCount(0, { timeout: 30_000 });
  await expect(cell).toContainText("Curiosity, my wording");

  await cell.click();
  await inspector.getByRole("button", { name: "Look up again" }).click();
  await ask.getByRole("button", { name: "Replace" }).click();
  await expect(cell).not.toContainText("Curiosity, my wording", { timeout: 30_000 });
});

test.use({ video: process.env.RAG_PDF_RECORD ? "on" : "off" });
test.describe("reading position", () => {
  test("following a citation keeps an exact return point", async ({ page }) => {
    await openReader(page);
    const found = page.locator('.pdf-page[data-page="1"] .region-found').first();
    await expect(found).toBeAttached();
    const box = await found.boundingBox();
    if (!box) throw new Error("No figure");
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await page.getByRole("toolbar", { name: "Selected area" }).getByRole("button", { name: "Explain", exact: true }).click();
    await answered(page);
    const reader = page.locator(".reader__doc .pdf-view");
    await reader.evaluate(node => { node.dispatchEvent(new WheelEvent("wheel")); node.scrollTop = 630; });
    await expect.poll(() => reader.evaluate(node => node.scrollTop)).toBe(630);
    await page.locator(".message--assistant").last().locator(".source-chip", { hasText: "Figure" }).click();
    const back = page.getByRole("button", { name: /Return to page/ });
    await expect(back).toBeVisible();
    await expect.poll(() => reader.evaluate(node => node.scrollTop)).toBeLessThan(600);
    if (process.env.RAG_PDF_RECORD) await page.screenshot({ path: "../.local-temp/reader-return.png" });
    await back.focus();
    await page.keyboard.press("Enter");
    await expect(back).toHaveCount(0);
    await expect.poll(() => reader.evaluate(node => Math.abs(node.scrollTop - 630))).toBeLessThan(2);
    await expect(reader).toBeFocused();
  });
});
