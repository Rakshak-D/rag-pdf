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
    await page.getByRole("button", { name: "Remove key and use Ollama" }).click();
    await expect(page.getByRole("combobox", { name: "Chat model" })).toBeVisible();
  } finally {
    await page.request.put("/api/generation", { data: { provider: "Ollama" }, headers });
    await page.request.put("/api/settings", { data: { keyword_only: config.keyword_only }, headers });
  }
});
