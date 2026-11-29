import { defineConfig } from "@playwright/test";
import { fileURLToPath } from "node:url";
import { selectPlaywrightBrowser } from "./e2e/browser-selection";

// Browser acceptance for the RAG-PDF application against a deterministic Ollama
// stand-in (tests/support/fake_ollama.py). Real-model acceptance is separate:
// scripts/product_acceptance.py.
const root = fileURLToPath(new URL("..", import.meta.url));
const python = process.env.PYTHON ?? (process.platform === "win32" ? `${root}.venv\\Scripts\\python.exe` : `${root}.venv/bin/python`);
const run = `${root}.local-temp/e2e-product-${process.pid}`;
const browser = selectPlaywrightBrowser(process.env.E2E_BROWSER, process.platform, process.env.E2E_BROWSER_EXECUTABLE_PATH);

export default defineConfig({
  testDir: "./e2e/product",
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
    screenshot: "only-on-failure",
  },
  webServer: [
    {
      command: `"${python}" -m tests.support.fake_ollama --port 11595 --token-delay 0.02`,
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
      },
    },
  ],
});
