import { expect, test, type Page } from "@playwright/test";

const viewports = [{ width: 1440, height: 900 }, { width: 390, height: 844 }];
const modes = ["document", "general"] as const;

function measure(page: Page) {
  return page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    const bounds = (node: Element) => {
      const { top, right, bottom, left } = node.getBoundingClientRect();
      return { top, right, bottom, left };
    };
    const transcript = document.querySelector<HTMLElement>(".chat-transcript");
    const bubbles = Array.from(document.querySelectorAll(".chat-message__user-text"));
    const bubble = bubbles.at(-1);
    const progress = document.querySelector(".chat-thinking");
    return {
      dock: bounds(document.querySelector(".chat-composer")!),
      firstBubble: bubbles[0] ? bounds(bubbles[0]) : null,
      bubble: bubble ? bounds(bubble) : null,
      progress: progress ? bounds(progress) : null,
      transcript: transcript ? bounds(transcript) : null,
      scrollTop: transcript?.scrollTop ?? 0,
      scrollRange: transcript ? transcript.scrollHeight - transcript.clientHeight : 0,
      order: Array.from(transcript?.children ?? [], (node) => node.matches(".chat-thinking") ? "pending" :
        node.matches(".chat-message--user") ? "user" : "reply"),
    };
  });
}

for (const viewport of viewports) {
  for (const mode of modes) {
    test(mode + " pending replies keep the composer docked at " + viewport.width + "px", async ({ page }) => {
      await page.setViewportSize(viewport);
      const endpoint = mode === "document" ? "/api/v1/ask" : "/api/v1/chat";
      const replies: Array<(answer: string) => void> = [];
      await page.route("**" + endpoint, async (route) => {
        const answer = await new Promise<string>((resolve) => replies.push(resolve));
        if (mode === "general") {
          await route.fulfill({ json: { mode, answer, model: "gemma4:e2b" } });
          return;
        }
        const response = await route.fetch();
        const fixture = await response.json();
        await route.fulfill({ response, json: { ...fixture, answer, text_evidence: [], referenced_citations: [] } });
      });

      try {
        await page.goto("/?mode=" + mode);
        const message = page.getByRole("textbox", { name: "Message" });
        const send = page.getByRole("button", { name: "Send message" });
        const progress = page.locator('.chat-thinking[role="status"]');
        const pendingText = mode === "document" ?
          /^Retrieving evidence and preparing an answer\u2026$/ : /^Waiting for the local model\u2026$/;
        const transcript = page.getByRole("log");
        const firstReply = page.locator(".chat-message--assistant").first();
        let dock: Awaited<ReturnType<typeof measure>>["dock"] | undefined;
        for (let turn = 1; turn <= 3; turn += 1) {
          const question = turn === 2 ?
            ("Second message " + "with more details ".repeat(viewport.width === 390 ? 14 : 28)).trim() :
            "Prompt number " + turn;
          await message.fill(question);
          await expect(send).toBeEnabled();
          const before = await measure(page);
          dock ??= before.dock;
          expect(before.dock).toEqual(dock);
          expect(dock.bottom).toBeLessThanOrEqual(viewport.height);
          if (turn === 2) expect(before.scrollRange).toBe(0);

          if (turn === 2) await send.click();
          else await message.press("Enter");
          await expect.poll(() => replies.length).toBe(turn);
          await expect(progress).toHaveText(pendingText);
          await expect(progress).toBeInViewport({ ratio: 1 });
          await expect(send).toBeDisabled();
          const pending = await measure(page);
          expect(pending.dock).toEqual(dock);
          expect(pending.order).toEqual([...Array.from({ length: turn - 1 }, () => ["user", "reply"]).flat(), "user", "pending"]);
          expect(pending.bubble!.top).toBeGreaterThanOrEqual(pending.transcript!.top - 1);
          expect(pending.bubble!.bottom).toBeLessThan(pending.progress!.top);
          expect(pending.progress!.bottom).toBeLessThanOrEqual(pending.transcript!.bottom);
          expect(pending.transcript!.bottom).toBeLessThanOrEqual(pending.dock.top);
          if (turn === 2) {
            expect(pending.scrollRange).toBeGreaterThan(0);
            expect(pending.scrollRange - pending.scrollTop).toBeLessThanOrEqual(1);
          }

          let manual: Awaited<ReturnType<typeof measure>> | undefined;
          if (turn === 3) {
            await transcript.hover();
            await page.mouse.wheel(0, -3000);
            await expect.poll(() => transcript.evaluate((node) => node.scrollTop)).toBe(0);
            manual = await measure(page);
            await expect(firstReply).toBeInViewport();
          }

          const lineCount = turn === 1 ? 12 : 16;
          const answer = Array.from({ length: lineCount }, (_, index) => "Reply " + turn + ", line " + (index + 1) + ".").join("\n");
          replies[turn - 1]!(answer);
          await expect(progress).toHaveCount(0);
          await expect(page.locator(".chat-message--assistant").last()).toContainText("Reply " + turn);
          const answered = await measure(page);
          expect(answered.dock).toEqual(dock);
          expect(answered.order).toEqual([...pending.order.slice(0, -1), "reply"]);
          if (turn === 1) expect(answered.bubble).toEqual(pending.bubble);
          if (turn === 2) expect(answered.scrollRange - answered.scrollTop).toBeLessThanOrEqual(1);
          if (manual) {
            expect(answered.scrollTop).toBe(manual.scrollTop);
            expect(answered.firstBubble).toEqual(manual.firstBubble);
          }
        }
      } finally {
        for (const release of replies) release("Fixture complete.");
      }
    });
  }
}
