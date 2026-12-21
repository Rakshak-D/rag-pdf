import { expect, test, type Page } from "@playwright/test";

// University-level technical answer (tests/support/technical_answer.md) rendered by the real app at the widths where
// it used to break: 320 CSS px up to a wide desktop. Nothing about a table, equation, URL or code block may make the
// page scroll sideways, and ordinary words must never be split across lines.
const widths = [320, 360, 390, 600, 768, 1024, 1440];

/** Words (not identifiers) that a line break cuts in two inside `selector`. */
async function brokenWords(page: Page, selector: string): Promise<string[]> {
  return page.evaluate((css) => {
    const found: string[] = [];
    for (const root of document.querySelectorAll(css)) {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const text = node.textContent ?? "";
        for (const match of text.matchAll(/[^\s\-–/_.:?&=#]+/g)) {
          const word = match[0];
          // A long identifier (snake_case, a path) is one token that may break only when wider than its cell.
          const index = match.index ?? 0;
          const start = text.lastIndexOf(" ", index) + 1;
          const end = text.indexOf(" ", index);
          const token = text.slice(start, end < 0 ? undefined : end);
          if (token.includes("_") || token.length > 20) continue;
          if (node.parentElement?.closest(".prose__url")) continue;
          if (word.length < 4 || word.length > 16 || /^https?/.test(word)) continue;
          const range = document.createRange();
          range.setStart(node, match.index ?? 0);
          range.setEnd(node, (match.index ?? 0) + word.length);
          const lines = new Set([...range.getClientRects()].filter((box) => box.width > 0).map((box) => Math.round(box.top)));
          if (lines.size > 1) found.push(word);
        }
      }
    }
    return found;
  }, selector);
}

async function ask(page: Page) {
  await page.goto("/");
  const box = page.getByRole("textbox", { name: "Message" });
  await box.fill("Show the technical sample");
  await page.keyboard.press("Enter");
  await expect(page.locator(".prose__table").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".message--assistant .caret")).toHaveCount(0, { timeout: 30_000 });
}

for (const width of widths) {
  test(`technical answer keeps its blocks inside the page at ${width}px`, async ({ browser, baseURL }) => {
    const context = await browser.newContext({ baseURL: baseURL!, viewport: { width, height: 900 }, reducedMotion: "reduce" });
    const page = await context.newPage();
    try {
      await ask(page);
      const page_ = await page.evaluate(() => ({
        doc: document.documentElement.scrollWidth, body: document.body.scrollWidth, view: window.innerWidth,
        scrollers: [...document.querySelectorAll<HTMLElement>(".conversation__scroll, .messages, .message--assistant, .prose")].map((el) => el.scrollWidth - el.clientWidth),
      }));
      expect(page_.doc, "page scrolls sideways").toBeLessThanOrEqual(page_.view);
      expect(page_.body).toBeLessThanOrEqual(page_.view);
      expect(page_.scrollers.every((extra) => extra <= 1), "the conversation column widened").toBe(true);

      if (width <= 640) {
        await page.locator(".conversation__scroll").evaluate(el => { el.scrollTop = 0; });
        const jump = page.locator(".jump-latest");
        await expect(jump).toBeVisible();
        await expect.poll(() => jump.evaluate(el => el.getBoundingClientRect().top -
          document.querySelector(".conversation__scroll")!.getBoundingClientRect().bottom)).toBeGreaterThanOrEqual(0);
      }
      // Every wide block lives in its own frame, inside the viewport.
      const frames = await page.locator(".tech, .code").evaluateAll((els) => els.map((el) => {
        const box = el.getBoundingClientRect();
        return { right: box.right, left: box.left, width: box.width, kind: el.className };
      }));
      expect(frames.length).toBeGreaterThanOrEqual(6);
      for (const frame of frames) {
        expect(frame.right, `${frame.kind} overflows`).toBeLessThanOrEqual(width + 0.5);
        expect(frame.left).toBeGreaterThanOrEqual(-0.5);
      }

      // Table cells: no ordinary word is cut, headers keep their words, columns keep a readable width.
      expect(await brokenWords(page, ".prose table, .prose p, .prose li")).toEqual([]);
      const headers = await page.locator(".prose th").evaluateAll((els) => els.map((el) => ({ text: el.textContent ?? "", width: el.getBoundingClientRect().width })));
      expect(headers.map((h) => h.text)).toEqual(expect.arrayContaining(["Parameters", "Memory at 32-bit", "Reference"]));
      for (const header of headers) expect(header.width, `${header.text} is too narrow`).toBeGreaterThanOrEqual(56);
      // The wide table scrolls inside its own region, it never widens the page.
      const region = page.locator(".prose__table").first();
      const sizes = await region.evaluate((el) => ({ scroll: el.scrollWidth, client: el.clientWidth }));
      if (width <= 768) expect(sizes.scroll).toBeGreaterThan(sizes.client);
      // The identifier stays in its cell.
      const identifier = page.locator(".prose td", { hasText: "tokenizer_configuration_identifier" }).first();
      const cell = await identifier.boundingBox();
      const frame = await region.boundingBox();
      expect(cell!.x + Math.min(cell!.width, 1)).toBeGreaterThanOrEqual(frame!.x - 1);
      if (process.env.RAG_PDF_SHOTS) await page.screenshot({ path: `${process.env.RAG_PDF_SHOTS}/technical-${width}.png`, fullPage: false });
    } finally { await context.close(); }
  });
}

test("a table can be copied as text and inspected at full size, and equations copy their LaTeX", async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL: baseURL!, viewport: { width: 390, height: 800 }, reducedMotion: "reduce",
    permissions: ["clipboard-read", "clipboard-write"], hasTouch: true });
  const page = await context.newPage();
  try {
    await ask(page);
    const table = page.locator(".tech--table").first();
    await table.getByRole("button", { name: "Copy table" }).click();
    // Windows clipboards carry CRLF line ends; the content is what matters.
    const copied = (await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, "\n");
    expect(copied.split("\n")[0]).toBe("Layer\tParameters\tMemory at 32-bit\tNotes on training stability at scale\tReference");
    expect(copied).toContain("Embedding\t50,257 × 768\t154 MB\tSparse updates help a great deal");
    await table.getByRole("button", { name: "Expand table" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.locator("table")).toBeVisible();
    expect(await dialog.evaluate((el) => el.getBoundingClientRect().right)).toBeLessThanOrEqual(390);
    await dialog.getByRole("button", { name: "Close" }).click();
    await expect(dialog).toHaveCount(0);
    const equation = page.locator(".tech--math").first();
    await equation.getByRole("button", { name: "Copy LaTeX" }).click();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("\\mathrm{Attention}(Q,K,V)");
  } finally { await context.close(); }
});
