import { defineConfig } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { existsSync, lstatSync, readdirSync, realpathSync, rmdirSync, unlinkSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { selectPlaywrightBrowser } from "./e2e/browser-selection";

// Browser acceptance for the RAG-PDF application against a deterministic Ollama
// stand-in (tests/support/fake_ollama.py). Real-model acceptance is separate:
// scripts/product_acceptance.py.
const root = fileURLToPath(new URL("..", import.meta.url));
const python = process.env.PYTHON ?? (process.platform === "win32" ? `${root}rag-env\\Scripts\\python.exe` : `${root}rag-env/bin/python`);
const run = resolve(root, ".local-temp", "e2e-product-" + randomUUID());

// The engine exits before its parent runner. Keep Playwright's failure report,
// but do not keep a new synthetic library on every run.
process.once("exit", () => {
  function discard(path: string) {
    const stat = lstatSync(path);
    if (stat.isSymbolicLink() || realpathSync.native(path) !== path) throw new Error("Linked test path");
    if (stat.isDirectory()) {
      for (const child of readdirSync(path)) discard(join(path, child));
      rmdirSync(path);
    } else if (stat.isFile()) unlinkSync(path);
  }
  if (existsSync(run)) {
    try { discard(run); }
    catch { console.warn("Test storage retained because a path was linked or still in use."); }
  }
});
const browser = selectPlaywrightBrowser(process.env.E2E_BROWSER, process.platform, process.env.E2E_BROWSER_EXECUTABLE_PATH);

export default defineConfig({
  testDir: "./e2e/product",
  // docs/product/BUG-HUNT.md's diagnostic: kept as evidence, written to pass while the defects exist.
  // Run it deliberately with BUG_HUNT_PROBE=1; the regressions are in workspace-regressions.spec.ts.
  testIgnore: process.env.BUG_HUNT_PROBE ? [] : ["**/bug-hunt-probe.spec.ts"],
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  outputDir: `${root}.local-temp/e2e-product-results`,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:5195",
    browserName: browser.browserName,
    ...(browser.channel ? { channel: browser.channel } : {}),
    ...(browser.executablePath ? { launchOptions: { executablePath: browser.executablePath } } : {}),
    headless: true,
    trace: "off",
    // Keep recordings limited to the journey spec when recording, including no key entry.
    video: process.env.RAG_PDF_RECORD === "1" && process.argv.some(arg => arg.endsWith("journey.spec.ts")) ? "on" : "off",
    screenshot: "only-on-failure",
  },
  webServer: [
    {
      command: `"${python}" -m tests.support.fake_ollama --port 11595 --token-delay 0.02 --vision --thinking`,
      cwd: root,
      url: "http://127.0.0.1:11595/api/version",
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: `"${python}" -m backend.product --port 5195`,
      cwd: root,
      url: "http://127.0.0.1:5195/api/health",
      reuseExistingServer: false,
      timeout: 30_000,
      env: {
        RAG_PDF_OLLAMA_URL: "http://127.0.0.1:11595",
        RAG_PDF_LIBRARY_DIR: `${run}/library`,
        RAG_PDF_STATE_DIR: `${run}/state`,
        RAG_PDF_TEMP_DIR: `${run}/tmp`,
        // The optional research embedders depend on this machine's environment: the journeys use the fake Ollama only.
        RAG_PDF_RESEARCH_PYTHON: "off",
      },
    },
  ],
});
