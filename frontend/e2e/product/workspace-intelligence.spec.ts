import { expect, test, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";

// Selection control, collected evidence, thinking, naming, memory and Compare, against the
// deterministic Ollama stand-in. What real models understand is verified separately.
const mars = fileURLToPath(new URL("../../../data/pdf/mars-science-laboratory.pdf", import.meta.url));
const title = "Mars science laboratory";
const headers = { "X-RAG-PDF": "1" };

async function openReader(page: Page) {
  await page.addInitScript(() => { try { window.localStorage.setItem("rag-pdf.reader.panel", "closed"); } catch { /* preference only */ } });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto("/library");
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
  await page.waitForTimeout(500);
  if (!(await page.locator(".doc-card", { hasText: title }).count())) await page.locator("input[type=file]").first().setInputFiles(mars);
  const card = page.locator(".doc-card", { hasText: title });
  await expect(card).toHaveAttribute("data-state", "ready", { timeout: 60_000 });
  await card.getByRole("link", { name: new RegExp(title) }).click();
  await expect(page.locator('.pdf-page[data-page="1"] .textLayer span').nth(5)).toBeAttached({ timeout: 20_000 });
}

const rect = async (page: Page, selector: string) => {
  const box = await page.locator(selector).boundingBox();
  if (!box) throw new Error(`${selector} is not visible`);
  return box;
};
const settled = (page: Page) => page.locator(".region-box").evaluate((box) => Promise.all(box.getAnimations().map((item) => item.finished)).then(() => true));

async function drag(page: Page, from: [number, number], to: [number, number]) {
  await page.mouse.move(...from);
  await page.mouse.down();
  await page.mouse.move(...to, { steps: 10 });
  await page.mouse.up();
}

test("a selected area is adjusted one edge at a time, and an outline can be traced by hand", async ({ page }) => {
  await openReader(page);
  const sheet = await rect(page, '.pdf-page[data-page="1"]');
  await page.getByRole("button", { name: "Select an area" }).click();
  await drag(page, [sheet.x + 80, sheet.y + 90], [sheet.x + 380, sheet.y + 250]);
  await settled(page);
  const first = await rect(page, ".region-box");

  // The east handle moves the right edge only.
  const east = await rect(page, ".region-box__handle--e");
  await drag(page, [east.x + east.width / 2, east.y + east.height / 2], [east.x + 70, east.y + 60]);
  await expect.poll(async () => Math.round((await rect(page, ".region-box")).width - first.width)).toBeGreaterThan(40);
  const wide = await rect(page, ".region-box");
  expect([Math.round(wide.x - first.x), Math.round(wide.y - first.y), Math.round(wide.height - first.height)]).toEqual([0, 0, 0]);

  // A slip of a pixel is a click, not a move; Escape abandons a drag.
  await drag(page, [wide.x + 60, wide.y + 40], [wide.x + 61, wide.y + 41]);
  expect(await rect(page, ".region-box")).toEqual(wide);
  await page.mouse.move(wide.x + 60, wide.y + 40);
  await page.mouse.down();
  await page.mouse.move(wide.x + 200, wide.y + 200, { steps: 5 });
  await expect(page.getByRole("toolbar", { name: "Selected area" })).toHaveCount(0); // nothing floats over a drag
  await page.keyboard.press("Escape");
  await page.mouse.up();
  await expect.poll(async () => Math.round((await rect(page, ".region-box")).x)).toBe(Math.round(wide.x));
  await expect(page.getByRole("toolbar", { name: "Selected area" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(".region-box")).toHaveCount(0);

  // Freeform: trace a triangle, then use its plain rectangle instead.
  await page.getByRole("button", { name: "Select an area" }).click();
  await page.getByRole("button", { name: "Freeform" }).click();
  await page.mouse.move(sheet.x + 100, sheet.y + 120);
  await page.mouse.down();
  for (const [x, y] of [[300, 120], [200, 320], [101, 122]] as const) await page.mouse.move(sheet.x + x, sheet.y + y, { steps: 14 });
  await page.mouse.up();
  await expect(page.locator(".region-box--shaped")).toBeFocused();
  const corners = page.locator(".region-box__point:not(.region-box__point--middle)");
  await expect.poll(() => corners.count()).toBeGreaterThanOrEqual(3);
  expect(await corners.count()).toBeLessThanOrEqual(24);
  await page.getByRole("toolbar", { name: "Selected area" }).getByRole("button", { name: "More actions" }).click();
  await page.getByRole("menu").getByText("Use the whole rectangle").click();
  await expect(page.locator(".region-box--shaped")).toHaveCount(0);
  await expect(page.locator(".region-box__handle")).toHaveCount(8);
});

test("passages and pictures are collected, reviewed, asked about together and cited", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await openReader(page);
  await expect(page.locator('.pdf-page[data-page="1"] .region-found').first()).toBeAttached({ timeout: 20_000 });
  const span = page.locator('.pdf-page[data-page="1"] .textLayer span', { hasText: "Mars Science Laboratory mission" }).first();
  const line = await span.boundingBox();
  if (!line) throw new Error("no text");

  // Ctrl while selecting adds the passage without opening the toolbar.
  await page.keyboard.down("Control");
  await drag(page, [line.x + 2, line.y + line.height / 2], [line.x + line.width - 2, line.y + line.height / 2]);
  await page.keyboard.up("Control");
  const tray = page.getByRole("region", { name: "Collected selections" });
  await expect(tray).toContainText("1");
  await expect(page.locator(".selection-bar")).toHaveCount(0);

  await page.getByRole("button", { name: /Select figure: Curiosity touches down/ }).evaluate((element: HTMLButtonElement) => element.click());
  await page.getByRole("toolbar", { name: "Selected area" }).getByRole("button", { name: "Add to collection" }).click();
  await expect(page.locator(".pdf-collected__n")).toHaveCount(2);

  await tray.getByRole("button", { name: "Review 2 collected" }).click();
  const review = page.getByRole("dialog", { name: "2 collected" });
  await expect(review.locator(".evidence-item")).toHaveCount(2);
  const panel = await review.boundingBox();
  expect(panel && panel.y >= 0 && panel.y + panel.height <= 1000).toBe(true); // on screen, pictures included
  await page.keyboard.press("Escape");

  await tray.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(tray).toHaveCount(0);
  await expect(page.locator(".composer__evidence .evidence-item")).toHaveCount(2);
  await page.getByRole("textbox", { name: "Message" }).fill("What do these show?");
  await page.keyboard.press("Enter");
  const answer = page.locator(".reader__panel .message--assistant").last();
  await expect(answer).toHaveAttribute("aria-busy", "false", { timeout: 30_000 });
  await expect(answer).toContainText("Looked at a figure");
  await expect(page.locator(".reader__panel .evidence-list--message .evidence-item")).toHaveCount(2);
  await answer.locator(".source-chip").first().click();
  await expect(page.locator(".pdf-page__highlight, .pdf-outline--evidence").first()).toBeAttached();
  // Sent evidence left the composer when the question was accepted; it can be attached again on purpose.
  await expect(page.locator(".composer__evidence")).toHaveCount(0);
  await page.locator(".reader__panel .message--user").last().getByRole("button", { name: "Attach these again" }).click();
  await expect(page.locator(".composer__evidence .evidence-item")).toHaveCount(2);
  await page.getByRole("button", { name: "Remove all" }).click();
  await expect(page.locator(".composer__evidence")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("a short question names its conversation, with no sentence above the answer", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Message" }).fill("explain about me");
  await page.keyboard.press("Enter");
  const answer = page.locator(".message--assistant").last();
  await expect(answer).toHaveAttribute("aria-busy", "false", { timeout: 30_000 });
  await expect(page.locator(".chat-head__title")).not.toHaveText("New conversation");
  await expect(answer.getByText(/General answer/)).toHaveCount(0);
  await expect(answer.getByRole("img", { name: /General answer, not from your documents/ })).toBeVisible();
});

test("thinking is offered for a model that can, shown apart, and remembered", async ({ page, request }) => {
  const status = await (await request.get("/api/status", { headers })).json();
  const thinker = (status.models as Array<{ name: string; thinking_options: string[] }>).find((model) => model.thinking_options.includes("on"));
  if (!thinker) throw new Error("the stand-in offers no thinking model");
  await request.put("/api/settings", { headers, data: { chat_model: thinker.name } });
  try {
    await page.goto("/");
    const control = page.getByRole("button", { name: "Think", exact: true });
    await expect(control).toHaveAttribute("aria-pressed", "false");
    await control.click();
    await page.getByRole("textbox", { name: "Message" }).fill("why is the sky blue?");
    await page.keyboard.press("Enter");
    const answer = page.locator(".message--assistant").last();
    await expect(answer).toHaveAttribute("aria-busy", "false", { timeout: 30_000 });
    const toggle = answer.locator(".reasoning__toggle");
    await expect(toggle).toContainText("Thought for");
    await expect(answer.locator(".reasoning__text")).toHaveCount(0); // closed by default
    await toggle.click();
    await expect(answer.locator(".reasoning__text")).toContainText("weigh the question");
    await expect(answer.locator(".prose")).not.toContainText("weigh the question");
    await page.reload();
    await expect(page.locator(".reasoning__toggle")).toBeVisible();
    await expect(page.getByRole("button", { name: "Think", exact: true })).toHaveAttribute("aria-pressed", "true");
  } finally {
    await request.put("/api/settings", { headers, data: { chat_model: null } });
  }
});

test("memory is opt-in, editable and removable, and a comparison says what it cannot read", async ({ page, request }) => {
  await page.goto("/settings");
  const on = page.getByRole("switch", { name: "Use memory" });
  await expect(on).not.toBeChecked();
  await on.click();
  await page.getByLabel("Add something to remember").fill("I study geology.");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.locator(".memory__item")).toHaveCount(1);
  await page.goto("/");
  await page.getByRole("textbox", { name: "Message" }).fill("what should I read next?");
  await page.keyboard.press("Enter");
  await expect(page.locator(".message__memory")).toBeVisible({ timeout: 30_000 });
  await page.goto("/settings");
  await page.getByRole("button", { name: "Delete all" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete all" }).click();
  await expect(page.locator(".memory__item")).toHaveCount(0);
  await page.getByRole("switch", { name: "Use memory" }).click();

  const documents = (await (await request.get("/api/documents", { headers })).json()).documents as Array<{ id: string }>;
  const table = await (await request.post("/api/comparisons", { headers, data: { document_ids: [documents[0]?.id], fields: ["Images", "Quorbit"] } })).json();
  await page.goto(`/compare/${table.id}`);
  await page.getByRole("button", { name: /Fill table/ }).click();
  await expect(page.getByText("Needs the pictures")).toBeVisible({ timeout: 30_000 });
});
