import { expect, test, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";

// Selecting pictures in the reader, against the deterministic Ollama stand-in (which includes a model
// that takes images). What real vision models understand is verified separately.
const mars = fileURLToPath(new URL("../../../data/pdf/mars-science-laboratory.pdf", import.meta.url));
const title = "Mars science laboratory";

async function openReader(page: Page) {
  await page.addInitScript(() => { try { window.localStorage.setItem("rag-pdf.reader.panel", "closed"); } catch { /* preference only */ } });
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto("/library");
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
  await page.waitForTimeout(500);
  if (!(await page.locator(".doc-card", { hasText: title }).count())) {
    await page.locator("input[type=file]").first().setInputFiles(mars);
  }
  const card = page.locator(".doc-card", { hasText: title });
  await expect(card).toHaveAttribute("data-state", "ready", { timeout: 60_000 });
  await card.getByRole("link", { name: new RegExp(title) }).click();
  await expect(page.locator('.pdf-page[data-page="1"] .textLayer span').nth(5)).toBeAttached({ timeout: 20_000 });
  await expect(page.locator('.pdf-page[data-page="1"] .region-found').first()).toBeAttached({ timeout: 20_000 });
}

/** Wait for the box's short entrance animation, which scales it, before measuring. */
const settled = (page: Page) => page.locator(".region-box").evaluate((box) => Promise.all(box.getAnimations().map((animation) => animation.finished)).then(() => true));

/** Where the selected box sits, as fractions of its page (so zoom does not matter). */
async function placed(page: Page): Promise<number[]> {
  const sheet = await page.locator('.pdf-page[data-page="1"]').boundingBox();
  const box = await page.locator(".region-box").boundingBox();
  if (!sheet || !box) return [9, 9, 9, 9];
  return [(box.x - sheet.x) / sheet.width, (box.y - sheet.y) / sheet.height, box.width / sheet.width, box.height / sheet.height];
}

test("a picture can be selected, asked about, cited, saved and found again", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await openReader(page);
  const bar = page.getByRole("toolbar", { name: "Selected area" });

  // Clicking inside a detected picture selects it.
  const found = page.locator('.pdf-page[data-page="1"] .region-found', { has: page.getByRole("button", { name: /Curiosity touches down/ }) });
  const target = await found.boundingBox();
  if (!target) throw new Error("picture not found");
  await page.mouse.click(target.x + target.width / 2, target.y + target.height / 2);
  await expect(page.locator(".region-box")).toBeVisible();
  await expect(bar).toBeVisible();
  await settled(page);
  const before = await placed(page);

  // It stays on the same part of the page through zoom.
  await page.getByRole("button", { name: "Zoom in" }).click();
  await expect(page.getByText("125%")).toBeVisible();
  await page.waitForTimeout(800);
  await expect.poll(async () => Math.max(...(await placed(page)).map((value, index) => Math.abs(value - (before[index] ?? 0))))).toBeLessThan(0.004);
  await page.getByRole("button", { name: "Zoom out" }).click();

  await bar.getByRole("button", { name: "More actions" }).click();
  await page.getByRole("menu").getByText("Enlarge").click();
  // A fresh high-resolution crop runs in the isolated PDF worker. Wait for
  // this specific response and decode, so a broken image fails immediately.
  const enlarged = page.getByRole("dialog").locator("img");
  await expect(enlarged).toBeAttached();
  const width = await enlarged.evaluate(async (image: HTMLImageElement) => {
    await image.decode();
    return image.naturalWidth;
  });
  expect(width).toBeGreaterThan(800);
  await page.getByRole("button", { name: "Done" }).click();

  // Save it: the outline stays on the page.
  await bar.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByRole("menu").getByText("Save to Notebook, blue").click();
  await expect(page.locator(".pdf-mark--figure.pdf-mark--blue")).toHaveCount(1);

  // Explain it in the document's conversation; the crop is shown and cited.
  // The panel can show a previous, already-idle turn while the crop is being
  // prepared. Synchronize with this submission before checking the final UI.
  // Chromium can discard the streaming response from its DevTools cache.
  // Observe a clone in the page, without resending or buffering the app's stream.
  const capture = await page.evaluateHandle(() => {
    const original = window.fetch;
    const body = new Promise<{ ok: boolean; text: string }>((resolve, reject) => {
      window.fetch = async (input, init) => {
        if (init?.method !== "POST" || !/\/api\/conversations\/[^/]+\/messages$/.test(String(input))
          || !String(init.body).includes("Explain this figure.")) return original(input, init);
        window.fetch = original;
        try {
          const response = await original(input, init);
          resolve(response.clone().text().then((text) => ({ ok: response.ok, text })));
          return response;
        } catch (error) {
          reject(error);
          throw error;
        }
      };
    });
    return { body };
  });
  await bar.getByRole("button", { name: "Explain", exact: true }).click();
  const body = await capture.evaluate((stream) => stream.body);
  await capture.dispose();
  expect(body.ok).toBe(true);
  const events = body.text.trim().split("\n").map((line) => JSON.parse(line));
  const accepted = events.find((event) => event.type === "accepted");
  expect(accepted?.message_id).toBeTruthy();
  expect(events.filter((event) => event.type === "error")).toEqual([]);
  expect(events.filter((event) => event.type === "done")).toMatchObject([
    { message: { id: accepted.message_id, role: "assistant", status: "complete" } },
  ]);
  const answer = page.locator(".reader__panel .message--assistant").last();
  await expect(answer).toHaveAttribute("aria-busy", "false", { timeout: 30_000 });
  await expect(answer).toContainText("Looked at a figure");
  await expect(page.locator(".reader__panel .message__quote img").last()).toBeVisible();
  // Once the question is accepted the picture belongs to the message, not to the next question.
  await expect(page.locator(".composer__quote--figure")).toHaveCount(0);
  await answer.locator(".source-chip", { hasText: "Figure" }).click();
  await expect(page.locator(".pdf-page__highlight--figure")).toHaveCount(1);

  // The Notebook keeps a picture of it, and leads back to the page.
  await page.goto("/notebook");
  await page.getByRole("button", { name: /^Figures/ }).first().click();
  const picture = page.locator(".note-card__figure img").first();
  await expect(picture).toBeVisible();
  await expect.poll(() => picture.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBeGreaterThan(100);
  await page.locator(".note-card__figure").first().click();
  await expect(page.locator(".pdf-mark--figure")).toHaveCount(1);
  expect(errors).toEqual([]);
});

test("any area can be selected by hand or keyboard without disturbing text selection", async ({ page }) => {
  await openReader(page);
  const sheet = page.locator('.pdf-page[data-page="1"]');
  const text = sheet.locator(".textLayer span", { hasText: "Mars Science Laboratory mission" }).first();
  const line = await text.boundingBox();
  if (!line) throw new Error("no text");
  const selectLine = async () => {
    await page.mouse.move(line.x + 2, line.y + line.height / 2);
    await page.mouse.down();
    await page.mouse.move(line.x + line.width - 2, line.y + line.height / 2, { steps: 10 });
    await page.mouse.up();
  };
  const selected = () => page.evaluate(() => window.getSelection()?.toString() ?? "");

  // Dragging over text selects text and no area.
  await selectLine();
  await expect.poll(selected).toContain("Science Laboratory");
  await expect(page.locator(".region-box")).toHaveCount(0);

  // The button starts drawing; one drag selects the area and ends drawing.
  await page.getByRole("button", { name: "Select an area" }).click();
  const paper = await sheet.boundingBox();
  if (!paper) throw new Error("no page");
  await page.mouse.move(paper.x + 60, paper.y + 60);
  await page.mouse.down();
  await page.mouse.move(paper.x + 360, paper.y + 220, { steps: 8 });
  await page.mouse.up();
  await expect(page.locator(".region-box")).toBeFocused();
  await expect(page.locator(".region-draw")).toHaveCount(0);
  expect(await selected()).toBe("");

  // Arrow keys move it, Shift resizes it, Escape closes it.
  await settled(page);
  const first = await page.locator(".region-box").boundingBox();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Shift+ArrowDown");
  await expect.poll(async () => {
    const now = await page.locator(".region-box").boundingBox();
    return now && first ? [Math.round(now.x - first.x), Math.round(now.height - first.height)] : null;
  }).toEqual([8, 8]);
  await page.keyboard.press("Escape");
  await expect(page.locator(".region-box")).toHaveCount(0);

  // Keyboard only: A, then Enter.
  await page.keyboard.press("a");
  await expect(page.locator(".region-draw").first()).toBeAttached();
  await page.keyboard.press("Enter");
  await expect(page.locator(".region-box")).toBeFocused();

  // Selecting text again replaces the area.
  await selectLine();
  await expect.poll(selected).toContain("Science Laboratory");
  await expect(page.locator(".region-box")).toHaveCount(0);
  await expect(page.locator(".selection-bar")).toHaveCount(1);
});
