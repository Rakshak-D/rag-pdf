import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";

test("encrypted backup previews, rejects wrong passwords and restores separately", async ({ page }) => {
  await page.goto("/settings");
  await page.getByRole("button", { name: "Backup and restore" }).click();
  await expect(page.getByText(/your backup is unencrypted/)).toBeVisible();
  const password = page.getByLabel("Backup password", { exact: false });
  const pass = "temporary test phrase";
  await password.fill(pass);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Save backup", exact: true }).click();
  const file = await (await download).path();
  const encrypted = await readFile(file);
  expect(encrypted.subarray(0,5).toString()).toBe("RAGB1");
  expect(encrypted.includes(Buffer.from("records"))).toBeFalsy();
  const input = page.getByLabel("Preview backup");
  await password.fill("incorrect password");
  await input.setInputFiles(file);
  await expect(page.getByText(/Wrong password/)).toBeVisible();
  await password.fill(pass);
  await input.setInputFiles(file);
  await page.getByRole("button", {name: "Restore to new profile"}).click();
  await expect(page.getByText(/Your current profile is unchanged/)).toBeVisible();
});
