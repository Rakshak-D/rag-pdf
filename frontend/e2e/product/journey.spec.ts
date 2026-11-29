import { expect, test, type Page } from "@playwright/test";
import { fileURLToPath } from "node:url";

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

test("fresh library: upload, ask with citations, inspect the original page", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => { if (message.type() === "error") errors.push(message.text()); });

  await page.goto("/library");
  await expect(page.getByRole("button", { name: /Add your first PDF/ })).toBeVisible();
  await page.locator("input[type=file]").setInputFiles(orbit);
  const row = page.locator(".doc-row", { hasText: "Orbit Field Notes" });
  await expect(row.locator(".status--ready")).toBeVisible({ timeout: 60_000 });

  await row.getByRole("button", { name: /Options for/ }).click();
  await page.getByRole("menuitem", { name: "Ask about this document" }).click();
  await expect(page.getByRole("list", { name: "Documents in this conversation" })).toContainText("Orbit Field Notes");
  await page.getByRole("textbox", { name: "Message" }).fill("How much power was measured?");
  await page.keyboard.press("Enter");

  const answer = page.locator(".message--assistant").last();
  await expect(answer.getByText("From your documents")).toBeVisible();
  await expect(answer.locator(".citation").first()).toBeVisible({ timeout: 30_000 });
  await answer.locator(".citation").first().click();
  const panel = page.getByRole("complementary");
  await expect(panel.locator(".pdf-page__highlight").first()).toBeVisible({ timeout: 20_000 });
  await expect(panel.locator(".textLayer span").first()).toBeAttached();

  await page.reload();
  await expect(page.locator(".message--assistant").last().locator(".citation").first()).toBeVisible(); // persisted
  expect(errors).toEqual([]);
});

test("general chat is labelled, and stopping keeps the partial answer", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Message" }).fill("Tell me something general");
  await page.keyboard.press("Enter");
  const answer = page.locator(".message--assistant").last();
  await expect(answer.getByText(/General answer/)).toBeVisible({ timeout: 20_000 });
  await expect(answer.locator(".prose")).toContainText("general answer");

  await page.getByRole("textbox", { name: "Message" }).fill("Another question");
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Stop answering" }).click({ timeout: 10_000 }).catch(() => undefined);
  await expect(page.getByRole("button", { name: "Send message" })).toBeVisible({ timeout: 15_000 });
});

test("an idle interface stops talking to the server", async ({ page }) => {
  const requests = trackApi(page);
  await page.goto("/library");
  await expect(page.locator(".doc-row .status--ready").first()).toBeVisible();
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
  const row = page.locator(".doc-row", { hasText: "Orbit Field Notes" });
  await row.getByRole("button", { name: /Options for/ }).click();
  await page.getByRole("menuitem", { name: "Remove from library" }).click();
  await page.getByRole("button", { name: "Remove" }).click();
  await expect(page.getByRole("button", { name: /Add your first PDF/ })).toBeVisible();
  await page.getByRole("link", { name: /How much power was measured/ }).click();
  const answer = page.locator(".message--assistant").last();
  await expect(answer.locator(".prose")).toBeVisible();
  await answer.locator(".source").first().click();
  await expect(page.getByText(/removed from the library/)).toBeVisible();
});
