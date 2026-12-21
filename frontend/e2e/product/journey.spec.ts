import { expect, test, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";

const record = process.env.RAG_PDF_RECORD === "1";
// Keep the same worker configuration as the other suites so the fresh-library journey runs in order.

const orbit = fileURLToPath(new URL("../../../examples/demo/Orbit_Field_Notes.pdf", import.meta.url));

function trackApi(page: Page): string[] {
  const requests: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/")) requests.push(`${request.method()} ${url.pathname}`);
  });
  return requests;
}

test.describe.configure({ mode: "serial" });

test("the local Library API is available to the app and rejects a foreign origin", async ({ page }) => {
  const library = page.waitForResponse(response =>
    new URL(response.url()).pathname === "/api/documents" && response.request().method() === "GET",
  );
  await page.goto("/library");
  const local = await library;
  expect(local.status()).toBe(200);
  expect(new URL(local.url()).origin).toBe(new URL(page.url()).origin);
  const rejected = await page.request.get(local.url(), { headers: { Origin: "https://foreign.example" } });
  expect(rejected.status()).toBe(403);
  expect(await rejected.json()).toMatchObject({ error: { code: "origin_rejected" } });
});

test("fresh library: upload, ask with citations, inspect the original page", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });

  await page.goto("/library");
  await expect(page.getByRole("button", { name: /Add your first PDF/ })).toBeVisible();
  await page.locator("input[type=file]").setInputFiles(orbit);
  const row = page.locator(".doc-card", { hasText: "Orbit Field Notes" });
  await expect(row).toHaveAttribute("data-state", "ready", { timeout: 60_000 });

  await row.getByRole("button", { name: /Options for/ }).click();
  await page.getByRole("menuitem", { name: "Ask about this document" }).click();
  await expect(page.getByRole("list", { name: "Documents in this conversation" })).toContainText("Orbit Field Notes");
  await page.getByRole("textbox", { name: "Message" }).fill("How much power was measured?");
  await page.keyboard.press("Enter");

  const answer = page.locator(".message--assistant").last();
  await expect(answer.getByText("From your documents")).toBeVisible();
  const citation = answer.getByRole("button", { name: /^Source \d+: Orbit Field Notes, page \d+$/ }).first();
  await expect(citation).toBeVisible({ timeout: 30_000 });
  await citation.focus();
  await expect(citation).toBeFocused();
  const preview = page.getByRole("tooltip").filter({ hasText: "Orbit Field Notes" });
  await expect(preview).toBeVisible();
  if (record) {
    await preview.evaluate(el => Promise.all(el.getAnimations().map(a => a.finished.then(() => undefined))));
    await page.screenshot({ path: test.info().outputPath("preview.png") });
  }
  await expect(page.getByRole("complementary")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(preview).toHaveCount(0);
  await expect(citation).toBeFocused();
  await page.keyboard.press("Enter");
  const panel = page.getByRole("complementary");
  await expect(panel.locator(".pdf-page__highlight").first()).toBeVisible({ timeout: 20_000 });
  await expect(panel.locator(".textLayer span").first()).toBeAttached();

  const splitter = panel.getByRole("separator", { name: "Resize the source panel" });
  await splitter.focus();
  await page.keyboard.press("Home");
  await expect(splitter).toHaveAttribute("aria-valuenow", "360");
  await page.keyboard.press("ArrowLeft");
  await expect(splitter).toHaveAttribute("aria-valuenow", "400");
  if (record) await page.screenshot({ path: test.info().outputPath("source.png") });
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await panel.getByRole("button", { name: "Copy with reference" }).click();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain((await panel.locator("blockquote").innerText()).trim());
  expect(copied).toMatch(/Orbit Field Notes, p\. \d+$/);
  await page.context().clearPermissions();

  // The conversation is named by the model after its first answer, in the sidebar and the header.
  await expect(page.locator(".conversation-row--active")).toContainText("Much Power Measured", { timeout: 15_000 });
  await expect(page.locator(".chat-head__title")).toContainText("Much Power Measured");

  let releaseStatus!: () => void;
  const statusGate = new Promise<void>(resolve => { releaseStatus = resolve; });
  await page.route("**/api/status", async route => {
    await statusGate;
    await route.continue();
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.locator(".message--assistant").last().locator(".citation").first()).toBeVisible(); // persisted
  await expect(page.locator(".conversation-row--active")).toContainText("Much Power Measured"); // the title persisted too
  await page.locator(".message--assistant").last().locator(".citation").first().click();
  await expect(page.getByRole("complementary").locator(".textLayer span").first()).toBeAttached();
  releaseStatus();
  expect(errors).toEqual([]);
});

test("reading workspace: highlight, notebook, search, overview, flashcards and a comparison table", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/library");
  await page.locator(".doc-card", { hasText: "Orbit Field Notes" }).getByRole("link", { name: /Orbit Field Notes/ }).click();
  const spans = page.locator('.pdf-page[data-page="1"] .textLayer span');
  await expect(spans.nth(2)).toBeAttached({ timeout: 20_000 });
  const start = await spans.nth(1).boundingBox();
  const end = await spans.nth(2).boundingBox();
  if (!start || !end) throw new Error("text layer not laid out");
  await page.mouse.move(start.x + 1, start.y + start.height / 2);
  await page.mouse.down();
  await page.mouse.move(end.x + end.width - 1, end.y + end.height / 2, { steps: 6 });
  await page.mouse.up();
  await page.getByRole("button", { name: "Highlight yellow" }).click();
  await expect(page.locator(".pdf-mark--yellow").first()).toBeVisible();

  await page.getByRole("button", { name: "Overview", exact: true }).click();
  await page.getByRole("button", { name: "Write overview" }).click();
  await expect(page.locator(".key-points li").first()).toBeVisible({ timeout: 30_000 });

  await page.goto("/notebook");
  await expect(page.locator(".note-card").first()).toContainText("Highlight");

  await page.keyboard.press("Control+k");
  await page.getByRole("combobox").fill("solar panel watts");
  await page.getByRole("option", { name: /Orbit Field Notes · p\. 1/ }).first().click();
  await expect(page.locator(".reader")).toBeVisible();

  await page.goto("/study");
  await page.getByRole("checkbox", { name: /Orbit Field Notes/ }).check();
  await page.getByRole("button", { name: /Make \d+ cards/ }).click();
  await expect(page.getByRole("button", { name: /Review \d+ due/ })).toBeVisible({ timeout: 30_000 });

  // A new table is built in place: documents become columns, facts become rows.
  await page.goto("/compare");
  await page.getByRole("button", { name: /Orbit Field Notes/ }).click();
  await page.getByRole("textbox", { name: "Add a fact to find" }).fill("electrical output");
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Fill 1 cell" }).click();
  await expect(page.locator(".grid-cell--found").first()).toContainText("184 watts", { timeout: 30_000 });
  expect(errors).toEqual([]);
});

test("general chat is labelled, and stopping keeps the partial answer", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Message" }).fill("Tell me something general");
  await page.keyboard.press("Enter");
  const answer = page.locator(".message--assistant").last();
  await expect(answer.getByRole("img", { name: /General answer, not from your documents/ })).toBeVisible({ timeout: 20_000 });
  await expect(answer.getByText("From your documents")).toHaveCount(0);
  await expect(answer.locator(".prose")).toContainText("general answer");

  await page.getByRole("textbox", { name: "Message" }).fill("Another question");
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Stop answering" }).click({ timeout: 10_000 }).catch(() => undefined);
  await expect(page.getByRole("button", { name: "Send message" })).toBeVisible({ timeout: 15_000 });
});

test("an idle interface stops talking to the server", async ({ page }) => {
  const requests = trackApi(page);
  await page.goto("/library");
  await expect(page.locator(".doc-card[data-state=ready]").first()).toBeVisible();
  await page.waitForTimeout(1500);
  const settled = requests.length;
  await page.waitForTimeout(4000);
  // No polling while nothing is being prepared: the repeated-request failure class cannot recur silently.
  expect(requests.slice(settled)).toEqual([]);
  expect(requests.filter((entry) => entry === "GET /api/status").length).toBeLessThanOrEqual(2);
});

test("phone layout has no horizontal scrolling and a working menu", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 760 });
  for (const path of ["/", "/library", "/settings"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
  await page.getByRole("button", { name: "Open menu" }).click();
  await page.getByRole("link", { name: /Library/ }).click();
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
});

test("removing a document cleans up and conversations keep their text", async ({ page }) => {
  await page.goto("/library");
  const row = page.locator(".doc-card", { hasText: "Orbit Field Notes" });
  await row.getByRole("button", { name: /Options for/ }).click();
  await page.getByRole("menuitem", { name: "Remove from library" }).click();
  await page.getByRole("button", { name: "Remove" }).click();
  await expect(page.getByRole("button", { name: /Add your first PDF/ })).toBeVisible();
  await page.getByRole("link", { name: /Much Power Measured/ }).click();
  const answer = page.locator(".message--assistant").last();
  await expect(answer.locator(".prose")).toBeVisible();
  await answer.locator(".source-chip").first().click();
  await expect(page.getByText(/removed from the library/)).toBeVisible();
});
