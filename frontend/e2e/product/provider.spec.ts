import { expect, test } from "@playwright/test";

test("choose a cloud model, reload without exposing the key, then return to local generation", async ({ page }) => {
  const headers = { "X-RAG-PDF": "1" };
  const config = await (await page.request.get("/api/settings")).json();
  const provider = page.getByRole("combobox", { name: "Answer provider" });
  try {
    await page.goto("/settings");
    await provider.click();
    await page.getByRole("option", { name: "Groq" }).click();
    await page.getByLabel("API key", { exact: true }).fill("fixture-private");
    await page.getByLabel("Model ID", { exact: true }).fill("fixture-model");
    await page.getByRole("button", { name: "Save provider" }).click();
    await expect(page.getByPlaceholder("Replace saved key")).toBeVisible();
    const checkbox = page.getByRole("checkbox", { name: /Keyword search only/ });
    await checkbox.check();
    await expect(page.getByText("Method", { exact: true })).toHaveCount(0);
    await page.reload();
    await expect(provider).toContainText("Groq");
    await expect(checkbox).toBeChecked();
    await expect(page.getByPlaceholder("Replace saved key")).toHaveValue("");
    expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain("fixture-private");
    await provider.click();
    await page.getByRole("option", { name: "Ollama" }).click();
    await page.getByRole("button", { name: "Use Ollama" }).click();
    await expect(page.getByRole("combobox", { name: "Chat model" })).toBeVisible();
  } finally {
    await page.request.put("/api/generation", { data: { provider: "Ollama" }, headers });
    await page.request.put("/api/settings", { data: { keyword_only: config.keyword_only }, headers });
  }
});

test("Grok survives Gemini, failed discovery, reload and explicit removal", async ({ page }) => {
  const headers = { "X-RAG-PDF": "1" };
  const select = page.getByRole("combobox", { name: "Answer provider" });
  const model = page.locator("#generation-model");
  const key = page.locator("#generation-key");
  const secret = crypto.randomUUID();
  const choose = async (name: string) => {
    await select.click();
    await page.getByRole("option", { name, exact: true }).click();
  };
  try {
    await page.goto("/settings");
    for (const provider of ["xAI", "Gemini"]) {
      await choose(provider);
      await key.fill(provider === "xAI" ? secret : crypto.randomUUID());
      await model.fill(provider + "-fixture");
      await page.getByRole("button", { name: "Save provider" }).click();
      await expect(key).toHaveAttribute("placeholder", "Replace saved key");
      await expect(key).toHaveValue("");
    }
    await page.reload();
    await choose("xAI");
    await expect(model).toHaveValue("xAI-fixture");
    await expect(key).toHaveValue("");
    await page.route("**/api/generation/models", route => route.fulfill({
      status: 401, json: { error: { code: "provider_auth", message: "Check the API key in Settings." } },
    }));
    await page.getByRole("button", { name: "List models" }).click();
    await expect(page.getByText("Check the API key in Settings.")).toBeVisible();
    await model.fill("grok-test");
    await page.getByRole("button", { name: "Save provider" }).click();
    await expect(page.getByText("Currently using Gemini.")).toHaveCount(0);
    await page.reload();
    await expect(select).toContainText("xAI");
    await expect(model).toHaveValue("grok-test");
    if (process.env.RAG_PDF_RECORD === "1") {
      await page.screenshot({path: test.info().outputPath("settings.png")});
    }
    expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(secret);
    await page.getByRole("button", { name: "Remove key", exact: true }).click();
    await page.getByRole("button", { name: "Confirm removal" }).click();
    await expect(select).toContainText("Ollama");
    await choose("Gemini");
    await expect(key).toHaveAttribute("placeholder", "Replace saved key");
    await choose("xAI");
    await expect(key).toHaveAttribute("placeholder", "Enter key");
  } finally {
    await page.request.put("/api/generation", { headers, data: { provider: "Ollama" } });
  }
});
