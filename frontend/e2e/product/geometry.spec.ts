import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

const orbit = readFileSync(new URL("../../../examples/demo/Orbit_Field_Notes.pdf", import.meta.url));

test("cover bounds, keyboard selection, upload proportions and fractional PDF raster", async ({ browser, baseURL }) => {
  const name = "ExplorationMeasurements".repeat(4);
  const context = await browser.newContext({ baseURL: baseURL!, deviceScaleFactor: 1.25, reducedMotion: "reduce" });
  const page = await context.newPage();
  try {
    await page.goto("/library");
    await page.locator("input[type=file]").setInputFiles({ name: name + ".pdf", buffer: orbit, mimeType: "application/pdf" });
    const row = page.locator(".doc-card[data-state=ready]", { hasText: name });
    await expect(row).toBeVisible({ timeout: 60000 });
    await row.locator("input").focus();
    await page.keyboard.press("Space");
    await row.locator(".cover").hover();
    const face = await row.locator(".cover").boundingBox();
    const tile = await page.locator(".add-tile").boundingBox();
    expect(tile?.height).toBeCloseTo(face!.height, 0);
    expect(await row.locator(".cover").evaluate(el => getComputedStyle(el, "::after").borderStyle)).toBe("solid");
    for (const route of ["/", "/study", "/compare/new"]) {
      await page.goto(route);
      const card = page.locator(".scope-doc, .source-pick").filter({ hasText: name }).first();
      const control = route === "/study" ? card.locator("input") : card;
      await control.focus();
      await page.keyboard.press("Space");
      for (const width of [360, 1280]) {
        await page.setViewportSize({ width, height: 760 });
        if (route === "/") {
          // Edge can present the old media query for the first frame of a resize.
          // Measure both faces in the same layout, at the requested viewport.
          await expect.poll(() => card.evaluate((el, target) => {
            const more = document.querySelector(".scope-doc__cover--more")?.getBoundingClientRect();
            const cover = el.querySelector(".cover")?.getBoundingClientRect();
            return window.innerWidth === target && !!cover && !!more && cover.width > 0 &&
              more.width === cover.width && more.height === cover.height;
          }, width)).toBe(true);
        }
        await expect(card.locator('[class$="__tick"]')).toBeVisible();
        expect(await card.evaluate(el => {
          const cover = el.querySelector(".cover")!;
          const page = cover.getBoundingClientRect();
          const wrapper = cover.parentElement!.getBoundingClientRect();
          const tick = el.querySelector('[class$="__tick"]')!.getBoundingClientRect();
          const title = el.querySelector('[class$="__title"]')!.getBoundingClientRect();
          const ring = getComputedStyle(cover, "::after");
          return ring.borderStyle === "solid" && ring.borderRadius === getComputedStyle(cover).borderRadius &&
            ring.inset === "0px" && wrapper.width === page.width && wrapper.height === page.height &&
            tick.top >= page.bottom && tick.right <= page.right + 0.5 && title.right <= el.getBoundingClientRect().right + 0.5 &&
            document.documentElement.scrollWidth <= innerWidth;
        })).toBe(true);
      }
    }
    await page.goto("/library");
    // An already-open tab can still reference a retired hashed reader chunk after an upgrade.
    await page.route("**/assets/PdfView-*.js", route => route.abort(), { times: 1 });
    await row.locator(".doc-card__title").click();
    await expect(page.getByRole("alert").filter({ hasText: "reader could not load" })).toBeVisible();
    await page.getByRole("button", { name: "Reload page" }).click();
    const canvas = page.locator(".pdf-page canvas").first();
    await expect.poll(() => canvas.evaluate(c => {
      const box = c.getBoundingClientRect();
      return box.width > 0 && Math.abs((c as HTMLCanvasElement).width - box.width * devicePixelRatio) <= 1;
    })).toBe(true);
  } finally {
    await page.goto("/library");
    const menu = page.locator(".doc-card", { hasText: name }).getByRole("button", { name: /Options for/ });
    if (await menu.waitFor({ timeout: 4000 }).then(() => true, () => false)) {
      await menu.click();
      await page.getByRole("menuitem", { name: "Remove from library" }).click();
      await page.getByRole("button", { name: "Remove", exact: true }).click();
      await expect(menu).toHaveCount(0);
    }
    await context.close();
  }
});

test("notebook preserves an unsaved draft across navigation and submits once", async ({ page }) => {
  await page.goto("/notebook");
  await page.getByRole("button", { name: "New note" }).click();
  const writer = page.locator("#notebook-new");
  await writer.fill("Review the orbital period");
  await page.getByRole("link", { name: /Library/ }).first().click();
  await page.getByRole("link", { name: /Notebook/ }).first().click();
  await expect(writer).toHaveValue("Review the orbital period");
  let saves = 0;
  await page.route("**/api/notes", async route => {
    if (route.request().method() === "POST") {
      saves++;
      await new Promise(resolve => setTimeout(resolve, 400));
      await route.fulfill({ status: 503, json: { error: { code: "unavailable" } } });
    } else await route.continue();
  });
  await writer.press("Control+Enter");
  await writer.press("Control+Enter");
  await expect(writer).toHaveJSProperty("readOnly", true);
  await expect(writer).toBeEditable();
  await expect(writer).toHaveValue("Review the orbital period");
  expect(saves).toBe(1);
  await page.locator(".writer").getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "New note" }).click();
  await expect(writer).toHaveValue("");
});
