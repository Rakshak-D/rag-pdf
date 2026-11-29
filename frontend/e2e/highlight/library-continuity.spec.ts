import { expect, test, type Page } from "@playwright/test";
import { SESSION_KEY } from "../../src/features/chat/conversations";
import { REQUIRED_RESOLVED_CONFIG_FIELDS } from "../../src/features/index-builds/configValidation";

const viewports = [{ width: 1440, height: 900 }, { width: 390, height: 844 }];
const paths = [
  { entry: "welcome", link: "Library", preparation: "Your first PDF awaits" },
  { entry: "prepare", link: "Prepare PDFs", preparation: "Prepare your documents" },
  { entry: "select", link: "Select a compatible index", preparation: "Use your prepared collection" },
  { entry: "review", link: "Review preparation in Library", preparation: "Preparation needs review" },
  { entry: "unavailable", link: "Open Library", preparation: "Unable to check documents" },
  { entry: "menu", link: "Library", preparation: "Your first PDF awaits" },
] as const;
type Entry = typeof paths[number]["entry"];
const manifest = "a".repeat(64);
const fingerprint = "b".repeat(64);
const build = "c".repeat(32);
const fixtureDocument = { document_id: "doc_" + "d".repeat(64), relative_path: "fixture.pdf", size_bytes: 100, sha256: "e".repeat(64) };
const report = {
  candidate_id: build, build_id: build, report_reference: "build-artifacts/" + build + "/build-report.json",
  compatibility: "report_match", reason_code: "report_matches", expected_index_fingerprint: fingerprint,
  document_manifest_hash: manifest, reported_index_fingerprint: fingerprint, reported_document_manifest_hash: manifest,
  report_status: "completed", reported_text_records: 1, reported_image_records: 0, check_level: "report", store_checked: false,
};
const config = {
  ...Object.fromEntries(REQUIRED_RESOLVED_CONFIG_FIELDS.map((field) => [field, null])),
  pdf_dir: "fixture",
  reset_collections_on_start: false,
  workbench_policy: { allow_destructive_index_reset: false, allow_collection_delete: false },
};

async function mockLibrary(page: Page, entry: Entry) {
  const empty = entry === "welcome" || entry === "menu";
  const existing = entry === "select" || entry === "review";
  await page.route("**/api/v1/index/selection", (route) => route.fulfill({ json: {
    selection_status: "unselected", revision: 0, selection: null, legacy_report_reference: null,
    reason_code: "index_not_selected", check_level: "report", store_checked: false,
  } }));
  await page.route("**/bootstrap-api/v1/bootstrap/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const { searchParams } = url;
    const limit = Number(searchParams.get("limit"));
    const offset = Number(searchParams.get("offset"));
    const send = (json: unknown, status = 200) => route.fulfill({ status, json });
    switch (url.pathname.split("/").at(-1)) {
      case "documents":
        return send({
          inventory_status: "available", documents: empty ? [] : [fixtureDocument], manifest_hash: manifest,
          total: empty ? 0 : 1, limit, offset, complete: true, max_upload_bytes: 1048576, max_pages: 200,
        });
      case "configuration":
        return send({ schema_version: "1", configuration_source: "trusted_server_defaults", resolved_config: config });
      case "preview":
        if (entry === "unavailable") return send({ error: { code: "preview_unavailable" } }, 503);
        return send({
          document_count: 1, manifest_hash: manifest, index_fingerprint: fingerprint, run_fingerprint: fingerprint,
          existing_index: existing, fresh_build_eligible: !existing, reason_code: existing ? "index_already_exists" : "fresh_build_available",
        });
      case "index-inventory": {
        const { limit: pageLimit, offset: pageOffset } = request.postDataJSON() as { limit: number; offset: number };
        const candidates = entry === "select" ? [report] : [];
        return send({
          expected_index_fingerprint: fingerprint, document_manifest_hash: manifest, candidates,
          total_candidates: candidates.length, limit: pageLimit, offset: pageOffset, complete: true, reason_code: "inventory_complete", check_level: "report", store_checked: false,
        });
      }
      case "jobs":
        return send({ jobs: [], limit, offset });
      default:
        return route.fallback();
    }
  });
}

for (const viewport of viewports) {
  for (const { entry, link, preparation } of paths) {
    test("Library continuity from " + entry + " at " + viewport.width + "px", async ({ page, baseURL }) => {
      await page.setViewportSize(viewport);
      const origin = new URL(baseURL!).origin;
      const documentLoads: string[] = [];
      const unexpectedWrites: string[] = [];
      await page.route("**/*", (route) => new URL(route.request().url()).origin === origin ? route.fallback() : route.abort());
      page.on("request", (request) => {
        const { pathname } = new URL(request.url());
        if (request.isNavigationRequest() && request.frame() === page.mainFrame()) documentLoads.push(pathname);
        if (request.method() !== "GET" && !pathname.endsWith("/preview") && !pathname.endsWith("/index-inventory")) {
          unexpectedWrites.push(pathname);
        }
      });
      await mockLibrary(page, entry);

      const mode = entry === "menu" ? "general" : "document";
      await page.goto("/?mode=" + mode);
      const draft = "Keep the " + mode + " chat draft.";
      const input = page.getByRole("textbox", { name: "Message" });
      await input.fill(draft);
      await expect(page).toHaveURL(/conversation=/);
      const conversationId = new URL(page.url()).searchParams.get("conversation");
      expect(conversationId).toBeTruthy();
      if (entry === "menu") await page.getByRole("button", { name: "Menu", exact: true }).click();
      const linkArea = entry === "menu" ? page.getByRole("navigation", { name: "Reading Desk menu" }) :
        entry === "welcome" ? page.getByRole("region", { name: "Start reading" }) : page.locator(".chat-blocked-actions");
      const libraryLink = linkArea.getByRole("link", { name: link, exact: true });
      await expect(libraryLink).toHaveAttribute("href", "/documents");
      await libraryLink.click();

      await expect(page).toHaveURL(origin + "/documents");
      const heading = page.getByRole("heading", { name: "Library", level: 1 });
      await expect(heading).toBeFocused();
      await expect(page.getByRole("heading", { name: preparation, exact: true })).toBeVisible();
      await expect(page.locator('.nav-item[aria-label="Library"]')).toHaveAttribute("aria-current", "page");
      const back = page.getByRole("link", { name: "Back to Chat", exact: true });
      await expect(back).toBeInViewport({ ratio: 1 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport.width);
      await page.keyboard.press("Tab");
      await expect(back).toBeFocused();
      await page.keyboard.press("Enter");

      await expect(page).toHaveURL(origin + "/");
      const activeConversationId = await page.evaluate((key) =>
        (JSON.parse(sessionStorage.getItem(key) ?? "{}") as { activeId?: string }).activeId, SESSION_KEY);
      expect(activeConversationId).toBe(conversationId);
      await expect(input).toHaveValue(draft);
      await expect(input).toBeFocused();
      expect(documentLoads).toEqual(["/"]);
      expect(unexpectedWrites).toEqual([]);
    });
  }
}
