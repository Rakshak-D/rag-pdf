import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { ComponentType } from "react";
import { REQUIRED_RESOLVED_CONFIG_FIELDS } from "./features/index-builds/configValidation";
import { decodeSession, SESSION_KEY } from "./features/chat/conversations";

let App: ComponentType = (() => null) as ComponentType;
beforeAll(async () => {
  vi.stubEnv("VITE_RAG_LOCAL_GATEWAY", "true");
  App = (await import("./App")).default;
});
afterAll(() => vi.unstubAllEnvs());
const originalCreateObjectURL = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
const originalRevokeObjectURL = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
const originalClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
afterEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  vi.unstubAllGlobals();
  if (originalCreateObjectURL) Object.defineProperty(URL, "createObjectURL", originalCreateObjectURL);
  else delete (URL as unknown as { createObjectURL?: unknown }).createObjectURL;
  if (originalRevokeObjectURL) Object.defineProperty(URL, "revokeObjectURL", originalRevokeObjectURL);
  else delete (URL as unknown as { revokeObjectURL?: unknown }).revokeObjectURL;
  if (originalClipboard) Object.defineProperty(navigator, "clipboard", originalClipboard);
  else delete (navigator as unknown as { clipboard?: unknown }).clipboard;
});

const health = { status: "ok", api_version: "v1" };
const runtime = { components: [] };
const models = {
  availability: "available",
  configured_model: "gemma4:e2b",
  configured_model_available: true,
  available_models: ["gemma4:e2b", "qwen2.5:3b"],
  error_code: null,
};
const unselected = {
  selection_status: "unselected", revision: 0, selection: null,
  legacy_report_reference: null, reason_code: "index_not_selected",
  check_level: "report", store_checked: false,
};
const selected = {
  selection_status: "selected", revision: 1,
  selection: {
    build_id: "c".repeat(32), report_reference: `build-artifacts/${"c".repeat(32)}/build-report.json`,
    document_manifest_hash: "b".repeat(64), index_fingerprint: "b".repeat(64), report_sha256: "b".repeat(64),
    configuration_snapshot_hash: "b".repeat(64), run_fingerprint: "b".repeat(64),
    report_status: "completed", selection_revision: 1,
  },
  legacy_report_reference: null, reason_code: "selection_verified", check_level: "report", store_checked: false,
};
const askAnswer = {
  query_id: "b".repeat(64), question: "What does the figure show?", outcome: "answered",
  answer: "The figure shows a steady rise [T1] [I1].", model_reported_insufficient_evidence: false,
  failure_code: null, model_identifier: "configured-model", index_fingerprint: "b".repeat(64),
  document_manifest_hash: "b".repeat(64), run_fingerprint: "b".repeat(64), context_fingerprint: "b".repeat(64),
  selected_build_id: "c".repeat(32), selected_report_sha256: "b".repeat(64), selection_revision: 1,
  text_evidence: [{ label: "T1", document_id: `doc_${"d".repeat(64)}`, source_path: "manual.pdf", page_number: 2,
    passage: "The figure rises from left to right.", record_id: "record-1", truncated: false }],
  image_evidence: [{ label: "I1", document_id: `doc_${"d".repeat(64)}`, source_path: "manual.pdf", page_number: 2,
    caption: "Chart evidence", record_id: "image-1", image_reference: "a".repeat(32), content_type: "image/png", size_bytes: 3 }],
  referenced_citations: ["T1", "I1"], warnings: [],
};

function jsonResponse(value: unknown, status = 200): Response {
  return Response.json(value, { status });
}

function mount(initialPath = "/?mode=general") {
  const router = createMemoryRouter([{ path: "*", element: <App /> }], { initialEntries: [initialPath] });
  render(<RouterProvider router={router} />);
  return router;
}

async function switchMode(user: ReturnType<typeof userEvent.setup>, label: "General Chat" | "Chat with PDFs") {
  await user.click(screen.getByRole("button", { name: "Menu" }));
  await user.click(screen.getByRole("button", { name: label }));
}

async function expectMode(user: ReturnType<typeof userEvent.setup>, label: "General Chat" | "Chat with PDFs", pressed: boolean, enabled = true) {
  await user.click(screen.getByRole("button", { name: "Menu" }));
  const button = screen.getByRole("button", { name: label, pressed });
  expect(button).toBeInTheDocument();
  if (enabled) expect(button).toBeEnabled(); else expect(button).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Menu" }));
}

async function openConversations(user: ReturnType<typeof userEvent.setup>) {
  if (screen.queryByRole("button", { name: "Close conversations" })) return;
  if (!screen.queryByRole("button", { name: "Conversations" })) {
    await user.click(screen.getByRole("button", { name: "Menu" }));
  }
  await user.click(screen.getByRole("button", { name: "Conversations" }));
}

function defaultFetch() {
  return vi.fn<typeof fetch>().mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/health") return jsonResponse(health);
    if (path === "/api/v1/runtime/models") return jsonResponse(runtime);
    if (path === "/api/v1/chat/models") return jsonResponse(models);
    if (path === "/api/v1/index/selection") return jsonResponse(unselected);
    if (path === "/bootstrap-api/v1/bootstrap/status") return jsonResponse({
      mode: "bootstrap", status: "running", accepting_jobs: true, worker_count: 1, queue_capacity: 2,
    });
    if (path.startsWith("/bootstrap-api/v1/bootstrap/documents")) {
      const url = new URL(path, "http://local.test");
      const limit = Number(url.searchParams.get("limit") ?? 50);
      const offset = Number(url.searchParams.get("offset") ?? 0);
      return jsonResponse({
      inventory_status: "available", documents: [], manifest_hash: "a".repeat(64), total: 0,
      limit, offset, complete: true, max_upload_bytes: 16 * 1024 * 1024, max_pages: 200,
      });
    }
    return jsonResponse({ error: { code: "not_found" } }, 404);
  });
}

function storedActiveConversationId(): string {
  const raw = window.sessionStorage.getItem(SESSION_KEY);
  return raw ? (JSON.parse(raw) as { activeId: string }).activeId : "";
}

function seededConversation(messageCount: number, unfinished = false) {
  const id = "boundary-conversation";
  const messages = Array.from({ length: messageCount }, (_, index) => ({
    id: `boundary-message-${index}`,
    role: unfinished && index === messageCount - 1 ? "user" : index % 2 === 0 ? "user" : "assistant",
    mode: "general",
    text: `Existing message ${index}`,
  }));
  return {
    version: 1,
    activeId: id,
    conversations: [{ id, mode: "general", messages, generalTurns: [], question: "" }],
    lastActiveByMode: { general: id },
  };
}

describe("chat-first local application", () => {
  it("shows only Chat, Library and Settings in primary navigation without token entry", async () => {
    vi.stubGlobal("fetch", defaultFetch());
    mount();
    const navigation = screen.getByRole("navigation", { name: "Primary navigation" });
    expect(withinLinks(navigation)).toEqual(["Chat", "Library", "Settings"]);
    expect(screen.getByRole("region", { name: "Conversation" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Bearer token")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Bootstrap bearer token")).not.toBeInTheDocument();
  });

  it("opens the reading-first sample screen for a new local session", async () => {
    vi.stubGlobal("fetch", defaultFetch());
    mount("/");
    expect(await screen.findByRole("region", { name: "Start reading" })).toBeInTheDocument();
    expect(screen.getByText("Mars Science Laboratory factsheet", { exact: true })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Sample questions" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Message" })).toBeInTheDocument();
  });

  it("collapses and expands the sidebar while preserving accessible navigation names", async () => {
    vi.stubGlobal("fetch", defaultFetch());
    const user = userEvent.setup();
    mount();
    const navigation = screen.getByRole("navigation", { name: "Primary navigation" });
    await user.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(within(navigation).getByRole("link", { name: "Library" })).toHaveAttribute("title", "Library");
    expect(screen.getByRole("button", { name: "Expand sidebar" })).toHaveAttribute("aria-expanded", "false");
    await user.click(screen.getByRole("button", { name: "Expand sidebar" }));
    expect(screen.getByRole("button", { name: "Collapse sidebar" })).toHaveAttribute("aria-expanded", "true");
  });

  it("keeps research tools discoverable while preserving their bookmarked routes", async () => {
    vi.stubGlobal("fetch", defaultFetch());
    const user = userEvent.setup();
    const router = mount("/research");
    expect(await screen.findByRole("heading", { name: "Advanced Research" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Advanced research tools" })).toHaveAccessibleName();
    expect(screen.getByRole("link", { name: /Results/ })).toHaveAttribute("href", "/artifacts");
    expect(screen.getByRole("link", { name: /Evaluations/ })).toHaveAttribute("href", "/experiments/evaluation");
    expect(withinLinks(screen.getByRole("navigation", { name: "Primary navigation" }))).toEqual(["Chat", "Library", "Settings"]);
    await user.click(screen.getByRole("link", { name: /Results/ }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/artifacts"));
    expect(await screen.findByRole("heading", { name: "Results" })).toBeInTheDocument();
    expect(screen.getByText("Advanced Research", { exact: true })).toBeInTheDocument();
  });

  it("serves general chat with bounded in-tab conversation history and no bearer header", async () => {
    const fetcher = defaultFetch();
    fetcher.mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/health") return jsonResponse(health);
      if (path === "/api/v1/runtime/models") return jsonResponse(runtime);
      if (path === "/api/v1/chat/models") return jsonResponse(models);
      if (path === "/api/v1/chat") {
        const body = JSON.parse(String(init?.body)) as { question: string; history: unknown[]; model?: string };
        return jsonResponse({ mode: "general", answer: `Reply to ${body.question}`, model: body.model ?? "gemma4:e2b" });
      }
      return jsonResponse({ error: { code: "not_found" } }, 404);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    mount();
    const input = screen.getByRole("textbox", { name: "Message" });
    await user.type(input, "First question");
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Reply to First question")).toBeInTheDocument();
    await user.type(input, "Follow-up");
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Reply to Follow-up")).toBeInTheDocument();
    const chatCalls = fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat");
    const second = JSON.parse(String(chatCalls[1]?.[1]?.body)) as { history: Array<{ user: string; assistant: string }> };
    expect(second.history).toEqual([{ user: "First question", assistant: "Reply to First question" }]);
    expect(fetcher.mock.calls.every(([, init]) => !new Headers(init?.headers).has("Authorization"))).toBe(true);
    expect(screen.getAllByText(/not document-grounded/i)).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "New chat" }));
    expect(screen.queryByText("Reply to First question")).not.toBeInTheDocument();
    await user.type(input, "Fresh conversation");
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Reply to Fresh conversation")).toBeInTheDocument();
    const third = JSON.parse(String(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")[2]?.[1]?.body)) as { history: unknown[] };
    expect(third.history).toEqual([]);
  });

  it("blocks empty Document Chat and offers Add PDF and explicit General Chat", async () => {
    const fetcher = defaultFetch();
    const fallback = fetcher.getMockImplementation()!;
    fetcher.mockImplementation(async (input, init) => {
      if (String(input) === "/api/v1/chat") return jsonResponse({ mode: "general", answer: "Independent of PDFs", model: models.configured_model });
      return fallback(input, init);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    mount();
    await switchMode(user, "Chat with PDFs");
    const input = screen.getByRole("textbox", { name: "Message" });
    await screen.findByText(/No PDFs imported/);
    expect(within(screen.getByRole("region", { name: "Start reading" })).getByRole("link", { name: "Library" })).toHaveAttribute("href", "/documents");
    expect(input).toBeEnabled();
    await user.type(input, "Draft before indexing");
    const send = screen.getByRole("button", { name: "Send message" });
    expect(send).toBeDisabled();
    await user.keyboard("{Enter}");
    await user.click(send);
    expect(fetcher.mock.calls.filter(([url]) => ["/api/v1/ask", "/api/v1/chat"].includes(String(url)))).toHaveLength(0);
    expect(input).toHaveValue("Draft before indexing");
    expect(screen.queryByText(/Enter to send/)).not.toBeInTheDocument();
    expect(input).toHaveAccessibleDescription(/Add a PDF in Library and select a prepared index before asking/);

    await user.click(screen.getByRole("button", { name: "Add PDF to your shared Library" }));
    expect(screen.getByLabelText("Choose a PDF")).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Close PDF upload" }));
    await user.click(screen.getByRole("button", { name: "Switch to General Chat" }));
    expect(screen.getByRole("log", { name: "General Chat messages" })).toBeInTheDocument();
    const generalInput = screen.getByRole("textbox", { name: "Message" });
    expect(generalInput).toHaveValue("");
    await user.type(generalInput, "Ordinary question");
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Independent of PDFs")).toBeInTheDocument();
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/ask")).toHaveLength(0);
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(1);
    await switchMode(user, "Chat with PDFs");
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Draft before indexing");
  });

  it.each([
    { state: "unselected", compatible: false, existing: false, action: "Prepare PDFs" },
    { state: "unselected", compatible: true, existing: true, action: "Select a compatible index" },
    { state: "stale", compatible: true, existing: true, action: "Select a compatible index" },
    { state: "stale", compatible: false, existing: false, action: "Prepare PDFs" },
    { state: "invalid", compatible: true, existing: true, action: "Select a compatible index" },
    { state: "invalid", compatible: false, existing: true, action: "Review preparation in Library" },
  ])("routes a $state index with compatible=$compatible and existing=$existing to $action", async ({ state, compatible, existing, action }) => {
    const manifest = selected.selection.document_manifest_hash;
    const fingerprint = selected.selection.index_fingerprint;
    const config = {
      ...Object.fromEntries(REQUIRED_RESOLVED_CONFIG_FIELDS.map(field => [field, null])),
      pdf_dir: "trusted-source",
      reset_collections_on_start: false,
      workbench_policy: { allow_destructive_index_reset: false, allow_collection_delete: false },
    };
    const selectedReport = {
      candidate_id: selected.selection.build_id, build_id: selected.selection.build_id,
      report_reference: selected.selection.report_reference, compatibility: "report_match", reason_code: "report_matches",
      expected_index_fingerprint: fingerprint, document_manifest_hash: manifest,
      reported_index_fingerprint: fingerprint, reported_document_manifest_hash: manifest,
      report_status: "completed", reported_text_records: 1, reported_image_records: 0, check_level: "report", store_checked: false,
    };
    const fetcher = defaultFetch();
    const fallback = fetcher.getMockImplementation()!;
    let finishInventory!: () => void;
    const inventoryReady = new Promise<void>((resolve) => { finishInventory = resolve; });
    fetcher.mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/v1/index/selection") {
        if (state === "unselected") return jsonResponse(unselected);
        if (state === "invalid") return jsonResponse({ ...unselected, selection_status: state, revision: null, reason_code: "selection_unavailable" });
        return jsonResponse({ ...selected, selection_status: state, reason_code: "selection_unavailable" });
      }
      if (path.startsWith("/bootstrap-api/v1/bootstrap/documents?")) {
        const query = new URL(path, "http://local.test").searchParams;
        return jsonResponse({
          inventory_status: "available", documents: [{ document_id: `doc_${"d".repeat(64)}`, relative_path: "sample.pdf", size_bytes: 100, sha256: "e".repeat(64) }],
          manifest_hash: manifest, total: 1, limit: Number(query.get("limit")), offset: Number(query.get("offset")),
          complete: true, max_upload_bytes: 1024 * 1024, max_pages: 200,
        });
      }
      if (path === "/bootstrap-api/v1/bootstrap/configuration") return jsonResponse({ schema_version: "1", configuration_source: "trusted_server_defaults", resolved_config: config });
      if (path === "/bootstrap-api/v1/bootstrap/preview") return jsonResponse({ document_count: 1, manifest_hash: manifest, index_fingerprint: fingerprint, run_fingerprint: fingerprint, existing_index: existing, fresh_build_eligible: !existing, reason_code: existing ? "index_already_exists" : "fresh_build_available" });
      if (path === "/bootstrap-api/v1/bootstrap/index-inventory") {
        const { limit, offset } = JSON.parse(String(init?.body)) as { limit: number; offset: number };
        const candidates = compatible ? [selectedReport] : existing ? [{
          ...selectedReport, compatibility: "failed", reason_code: "report_failed", report_status: "failed",
          reported_text_records: null, reported_image_records: null,
        }] : [];
        await inventoryReady;
        return jsonResponse({ expected_index_fingerprint: fingerprint, document_manifest_hash: manifest, candidates, total_candidates: candidates.length, offset, limit, complete: true, reason_code: "inventory_complete", check_level: "report", store_checked: false });
      }
      return fallback(input, init);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    mount("/?mode=document");
    const input = screen.getByRole("textbox", { name: "Message" });
    await waitFor(() => expect(fetcher).toHaveBeenCalledWith("/bootstrap-api/v1/bootstrap/index-inventory", expect.anything()));
    expect(input).toHaveAccessibleDescription(/Checking for a compatible prepared index/);
    finishInventory();
    const next = await screen.findByRole("link", { name: action });
    if (state === "stale") {
      const welcome = within(screen.getByRole("region", { name: "Start reading" }));
      expect(welcome.getByText("Your PDFs changed.", { exact: true })).toBeInTheDocument();
      expect(input).toHaveAccessibleDescription(compatible ? /Select a compatible index/ : /Prepare your PDFs/);
    }
    if (existing && !compatible) {
      expect(input).toHaveAccessibleDescription(/An existing index needs review/);
      expect(screen.queryByRole("link", { name: "Prepare PDFs" })).not.toBeInTheDocument();
    }
    await user.type(input, "Only answer from the sample");
    const send = screen.getByRole("button", { name: "Send message" });
    expect(send).toBeDisabled();
    await user.keyboard("{Enter}");
    await user.click(send);
    expect(fetcher.mock.calls.filter(([url]) => ["/api/v1/ask", "/api/v1/chat"].includes(String(url)))).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Switch to General Chat" })).toBeInTheDocument();
    await user.click(next);
    expect(await screen.findByRole("heading", { name: "Library", level: 1 })).toBeInTheDocument();
    if (existing && !compatible) {
      expect(await screen.findByRole("heading", { name: "Preparation needs review" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Prepare documents" })).not.toBeInTheDocument();
      expect(fetcher.mock.calls.some(([url, init]) => String(url).endsWith("/bootstrap/jobs") && init?.method === "POST")).toBe(false);
    }
  });

  it("adds a PDF from Chat to the shared collection and makes the prior selection stale", async () => {
    let uploaded = false;
    const document = { document_id: `doc_${"d".repeat(64)}`, relative_path: "New notes.pdf", size_bytes: 100, sha256: "e".repeat(64) };
    const priorSelection = { ...selected, selection: { ...selected.selection, document_manifest_hash: "a".repeat(64) } };
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/health") return jsonResponse(health);
      if (path === "/api/v1/runtime/models") return jsonResponse(runtime);
      if (path === "/api/v1/chat/models") return jsonResponse(models);
      if (path === "/api/v1/index/selection") return jsonResponse(priorSelection);
      if (path.startsWith("/bootstrap-api/v1/bootstrap/documents?") && init?.method !== "POST") {
        const query = new URL(path, "http://local.test").searchParams;
        const limit = Number(query.get("limit")); const offset = Number(query.get("offset"));
        return jsonResponse({ inventory_status: "available", documents: uploaded ? [document] : [], manifest_hash: uploaded ? "b".repeat(64) : "a".repeat(64), total: uploaded ? 1 : 0, limit, offset, complete: true, max_upload_bytes: 1024 * 1024, max_pages: 200 });
      }
      if (path === "/bootstrap-api/v1/bootstrap/documents" && init?.method === "POST") {
        uploaded = true;
        return jsonResponse({ outcome: "imported", document, manifest_hash: "b".repeat(64), max_upload_bytes: 1024 * 1024, error_code: null }, 201);
      }
      if (path === "/api/v1/ask") return jsonResponse({ error: { code: "should_not_ask" } }, 500);
      return jsonResponse({ error: { code: "not_found" } }, 404);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    mount();
    const file = new File(["%PDF-test"], "New notes.pdf", { type: "application/pdf" });
    await user.click(screen.getByRole("button", { name: "Add a PDF to your shared Library" }));
    await user.upload(screen.getByLabelText("Choose a PDF"), file);
    await user.click(screen.getByRole("button", { name: "Add PDF" }));
    expect(await screen.findByText(/added to your shared Library/)).toBeInTheDocument();
    const upload = fetcher.mock.calls.find(([url, init]) => String(url) === "/bootstrap-api/v1/bootstrap/documents" && init?.method === "POST");
    expect(upload?.[1]?.body).toBe(file);
    expect(fetcher.mock.calls.some(([url, init]) => String(url).includes("/bootstrap-api/v1/bootstrap/preview") ||
      (String(url) === "/bootstrap-api/v1/bootstrap/jobs" && init?.method === "POST"))).toBe(false);
    await switchMode(user, "Chat with PDFs");
    expect(await screen.findByText(/Your PDFs changed/)).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Start reading" })).getByRole("link", { name: "Library" })).toHaveAttribute("href", "/documents");
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
    expect(fetcher.mock.calls.every(([, init]) => !new Headers(init?.headers).has("Authorization"))).toBe(true);
  });

  it("finishes a Chat upload after Library navigation and preserves the draft and inventory", async () => {
    let uploaded = false;
    let releaseUpload: ((value: Response) => void) | undefined;
    const document = { document_id: `doc_${"d".repeat(64)}`, relative_path: "Navigation notes.pdf", size_bytes: 100, sha256: "e".repeat(64) };
    const fallback = defaultFetch();
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
      const path = String(input);
      if (path.startsWith("/bootstrap-api/v1/bootstrap/documents?") && init?.method !== "POST") {
        const query = new URL(path, "http://local.test").searchParams;
        const limit = Number(query.get("limit") ?? 50); const offset = Number(query.get("offset") ?? 0);
        return jsonResponse({ inventory_status: "available", documents: uploaded ? [document] : [], manifest_hash: uploaded ? "b".repeat(64) : "a".repeat(64), total: uploaded ? 1 : 0, limit, offset, complete: true, max_upload_bytes: 1024 * 1024, max_pages: 200 });
      }
      if (path === "/bootstrap-api/v1/bootstrap/documents" && init?.method === "POST") {
        return await new Promise<Response>((resolve) => { releaseUpload = resolve; });
      }
      return fallback(input, init);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    const router = mount();
    const composer = await screen.findByRole("textbox", { name: "Message" });
    await user.type(composer, "Keep this draft while the PDF uploads");
    await user.click(screen.getByRole("button", { name: "Add a PDF to your shared Library" }));
    await user.upload(screen.getByLabelText("Choose a PDF"), new File(["%PDF-test"], "Navigation notes.pdf", { type: "application/pdf" }));
    await user.click(screen.getByRole("button", { name: "Add PDF" }));
    expect(await screen.findByText("Adding PDF and confirming the collection…")).toBeInTheDocument();
    expect(releaseUpload).toBeTypeOf("function");

    await user.click(screen.getByRole("link", { name: "Library" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/documents"));
    expect(await screen.findByText("Your library starts here.")).toBeInTheDocument();
    uploaded = true;
    await act(async () => {
      releaseUpload?.(jsonResponse({ outcome: "imported", document, manifest_hash: "b".repeat(64), max_upload_bytes: 1024 * 1024, error_code: null }, 201));
    });

    await user.click(screen.getByRole("link", { name: "Chat" }));
    expect(await screen.findByText(/was added to your shared Library/)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Keep this draft while the PDF uploads");
    await user.click(screen.getByRole("link", { name: "Library" }));
    expect(await screen.findByText("Navigation notes.pdf", { exact: true })).toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: "Chat" }));
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Keep this draft while the PDF uploads");
    expect(fetcher.mock.calls.filter(([url, init]) => String(url) === "/bootstrap-api/v1/bootstrap/documents" && init?.method === "POST")).toHaveLength(1);
    expect(fetcher.mock.calls.some(([url, init]) => String(url).includes("/bootstrap-api/v1/bootstrap/preview") ||
      (String(url) === "/bootstrap-api/v1/bootstrap/jobs" && init?.method === "POST"))).toBe(false);
  });

  it("refreshes selection on window focus without discarding a drafted document question", async () => {
    let current: typeof unselected | typeof selected = unselected;
    const fallback = defaultFetch();
    const fetcher = vi.fn<typeof fetch>().mockImplementation((input, init) => {
      if (String(input) === "/api/v1/index/selection") return Promise.resolve(jsonResponse(current));
      if (String(input).startsWith("/bootstrap-api/v1/bootstrap/documents?") && init?.method !== "POST") {
        const query = new URL(String(input), "http://local.test").searchParams;
        const limit = Number(query.get("limit")); const offset = Number(query.get("offset"));
        return Promise.resolve(jsonResponse({
          inventory_status: "available", documents: [{ document_id: `doc_${"d".repeat(64)}`, relative_path: "demo.pdf", size_bytes: 512, sha256: "d".repeat(64) }],
          manifest_hash: "b".repeat(64), total: 1, limit, offset, complete: true, max_upload_bytes: 16 * 1024 * 1024, max_pages: 200,
        }));
      }
      return fallback(input, init);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup(); mount();
    await switchMode(user, "Chat with PDFs");
    await waitFor(() => expect(fetcher.mock.calls.some(([url]) => String(url) === "/api/v1/index/selection")).toBe(true));
    const composer = screen.getByRole("textbox", { name: "Message" });
    await user.type(composer, "Keep this draft");
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
    current = selected;
    fireEvent(window, new Event("focus"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled());
    expect(composer).toHaveValue("Keep this draft");
  });

  it("preserves conversation, draft and model history through Settings and Documents, then restores on reload", async () => {
    const fallback = defaultFetch();
    const requests: Array<{ question: string; history: unknown[] }> = [];
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockImplementation((url, init) => {
      if (String(url) === "/api/v1/chat") { const body = JSON.parse(String(init?.body)); requests.push(body); return Promise.resolve(jsonResponse({ mode: "general", model: "gemma4:e2b", answer: `Answer ${body.question}` })); }
      return fallback(url, init);
    }));
    const user = userEvent.setup(); const router = mount();
    await user.type(screen.getByRole("textbox", { name: "Message" }), "Remember the observatory{Enter}");
    await screen.findByText("Answer Remember the observatory");
    await user.type(screen.getByRole("textbox", { name: "Message" }), "My unsent draft");
    await act(async () => { await router.navigate("/settings"); });
    await act(async () => { await router.navigate("/documents"); });
    await act(async () => { await router.navigate("/"); });
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("My unsent draft");
    expect(screen.getByText("Answer Remember the observatory")).toBeVisible();
    cleanup(); mount();
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("My unsent draft");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await screen.findByText("Answer My unsent draft");
    expect(requests[1]?.history).toEqual([{ user: "Remember the observatory", assistant: "Answer Remember the observatory" }]);
    const firstId = storedActiveConversationId();
    await user.click(screen.getByRole("button", { name: "New chat" }));
    expect(screen.queryByText("Answer My unsent draft")).not.toBeInTheDocument();
    expect(firstId).toBeTruthy();
    await openConversations(user);
    await user.click(screen.getByRole("button", { name: "General Chat: Remember the observatory" }));
    expect(screen.getByText("Answer My unsent draft")).toBeVisible();
  });

  it("honors mode query navigation on a reused Chat workspace and preserves separate drafts", async () => {
    vi.stubGlobal("fetch", defaultFetch()); const user = userEvent.setup(); const router = mount();
    await user.type(screen.getByRole("textbox", { name: "Message" }), "General draft");
    await act(async () => { await router.navigate("/?mode=document"); });
    await expectMode(user, "Chat with PDFs", true);
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("");
    await user.type(screen.getByRole("textbox", { name: "Message" }), "PDF draft");
    await act(async () => { await router.navigate("/?mode=general"); });
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("General draft");
    await act(async () => { await router.navigate("/?mode=document"); });
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("PDF draft");
  });

  it("remembers the last selected conversation per mode and keeps URL, rail, reload and history aligned", async () => {
    vi.stubGlobal("fetch", defaultFetch()); const user = userEvent.setup(); const router = mount("/?mode=general");
    const activeId = () => storedActiveConversationId();
    const input = () => screen.getByRole("textbox", { name: "Message" });
    await user.type(input(), "General A draft"); const a = activeId();
    await user.click(screen.getByRole("button", { name: "New chat" }));
    await user.type(input(), "General C draft"); const c = activeId();
    await openConversations(user);
    await user.click(screen.getByRole("button", { name: "General Chat: General A draft" }));
    await switchMode(user, "Chat with PDFs");
    await user.type(input(), "PDF B draft"); const b = activeId();
    await switchMode(user, "General Chat");
    expect(activeId()).toBe(a); expect(input()).toHaveValue("General A draft");
    expect(router.state.location.search).toContain("mode=general");
    const generalUrl = `${router.state.location.pathname}${router.state.location.search}`;
    cleanup(); const restored = mount(generalUrl);
    expect(activeId()).toBe(a);
    await switchMode(user, "Chat with PDFs");
    expect(activeId()).toBe(b); expect(input()).toHaveValue("PDF B draft");
    await openConversations(user);
    await user.click(screen.getByRole("button", { name: "General Chat: General C draft" }));
    await expectMode(user, "General Chat", true);
    expect(activeId()).toBe(c); expect(input()).toHaveValue("General C draft");
    await act(async () => { await restored.navigate(-1); });
    expect(activeId()).toBe(b); expect(input()).toHaveValue("PDF B draft");
    await act(async () => { await restored.navigate(1); });
    expect(activeId()).toBe(c);
    await switchMode(user, "Chat with PDFs");
    await act(async () => { await restored.navigate(-1); });
    expect(activeId()).toBe(c); expect(input()).toHaveValue("General C draft");
    await openConversations(user);
    await user.click(screen.getByRole("button", { name: "Chat with PDFs: PDF B draft" }));
    expect(activeId()).toBe(b); expect(input()).toHaveValue("PDF B draft");
    await openConversations(user);
    await user.click(screen.getByRole("button", { name: "General Chat: General C draft" }));
    await act(async () => { await restored.navigate("/settings"); await restored.navigate("/"); });
    expect(activeId()).toBe(c); expect(input()).toHaveValue("General C draft");
  });

  it("waits for model discovery before sending a saved model preference", async () => {
    window.localStorage.setItem("rag-pdf.general-chat-preferences", JSON.stringify({version:1, selectedModel:"qwen2.5:3b", temperature:0.4, maxOutputTokens:64}));
    let resolveModels!: (value: Response) => void;
    const pendingModels = new Promise<Response>(resolve => { resolveModels = resolve; });
    const fallback = defaultFetch();
    const fetcher = vi.fn<typeof fetch>().mockImplementation((url, init) => String(url) === "/api/v1/chat/models" ? pendingModels : String(url) === "/api/v1/chat" ? Promise.resolve(jsonResponse({mode:"general",model:"qwen2.5:3b",answer:"Saved model response"})) : fallback(url, init));
    vi.stubGlobal("fetch", fetcher); const user = userEvent.setup(); mount();
    await user.type(screen.getByRole("textbox", {name:"Message"}), "Use my saved model");
    expect(screen.getByRole("button", {name:"Send message"})).toBeDisabled();
    await user.keyboard("{Enter}");
    expect(fetcher.mock.calls.some(([url]) => String(url) === "/api/v1/chat")).toBe(false);
    await act(async () => resolveModels(jsonResponse(models)));
    await user.click(screen.getByRole("button", {name:"Send message"}));
    await screen.findByText("Saved model response");
    const call = fetcher.mock.calls.find(([url]) => String(url) === "/api/v1/chat");
    expect(JSON.parse(String(call?.[1]?.body)).model).toBe("qwen2.5:3b");
  });

  it("keeps the active chat when history points to a deleted conversation", async () => {
    vi.stubGlobal("fetch", defaultFetch()); vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup(); const router = mount();
    await user.type(screen.getByRole("textbox", {name:"Message"}), "Preserve A");
    const a = storedActiveConversationId();
    await user.click(screen.getByRole("button", {name:"New chat"}));
    const deletedUrl = `${router.state.location.pathname}${router.state.location.search}`;
    await openConversations(user);
    await user.click(screen.getByRole("button", {name:"Delete conversation"}));
    await act(async () => { await router.navigate(deletedUrl); });
    await openConversations(user);
    expect(screen.getByRole("button", {name:"General Chat: Preserve A"})).toHaveAttribute("aria-current", "page");
    expect(screen.getAllByRole("button", {name:/General Chat:/})).toHaveLength(1);
    expect(screen.getByRole("textbox", {name:"Message"})).toHaveValue("Preserve A");
    expect(router.state.location.search).toContain(a);
  });

  it("blocks both keyboard and button submission when Ollama is unavailable", async () => {
    const fetcher = defaultFetch();
    fetcher.mockImplementation(async (input, _init) => {
      if (String(input) === "/health") return jsonResponse(health);
      if (String(input) === "/api/v1/runtime/models") return jsonResponse(runtime);
      if (String(input) === "/api/v1/chat/models") return jsonResponse({ ...models, availability: "unavailable", configured_model_available: false, available_models: [], error_code: "ollama_unavailable" });
      if (String(input) === "/api/v1/chat") return jsonResponse({ error: { code: "ollama_unavailable" } }, 503);
      return jsonResponse({ error: { code: "not_found" } }, 404);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    mount();
    const input = await screen.findByRole("textbox", { name: "Message" });
    await user.type(input, "Hello");
    const send = screen.getByRole("button", { name: "Send message" });
    expect(send).toBeDisabled();
    await user.keyboard("{Enter}");
    await user.click(send);
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(0);
    expect(input).toHaveValue("Hello");
    expect(screen.getByText("Can't reach the model. Start Ollama, then check again.")).toBeInTheDocument();
  });

  it("keeps Enter composition-safe and Shift+Enter inserts a newline", async () => {
    const fetcher = defaultFetch();
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    mount();
    const input = await screen.findByRole("textbox", { name: "Message" });
    await user.type(input, "First line");
    await user.keyboard("{Shift>}{Enter}{/Shift}");
    expect(input).toHaveValue("First line\n");
    fireEvent.compositionStart(input);
    fireEvent.keyDown(input, { key: "Enter", code: "Enter", isComposing: true });
    fireEvent.compositionEnd(input);
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(0);
    expect(input).toHaveValue("First line\n");
  });

  it("uses the final two message slots for a successful exchange and restores all 100 messages", async () => {
    window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(seededConversation(98)));
    const fetcher = defaultFetch();
    const fallback = fetcher.getMockImplementation()!;
    fetcher.mockImplementation(async (input, init) => {
      if (String(input) === "/api/v1/chat") return jsonResponse({ mode: "general", answer: "Final retained answer", model: "gemma4:e2b" });
      return fallback(input, init);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    const route = "/?mode=general&conversation=boundary-conversation";
    mount(route);
    await user.type(screen.getByRole("textbox", { name: "Message" }), "Final retained question");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("Final retained answer")).toBeInTheDocument();
    const saved = decodeSession(window.sessionStorage.getItem(SESSION_KEY) ?? "");
    expect(saved.conversations[0]?.messages).toHaveLength(100);
    cleanup();
    mount(route);
    const restored = decodeSession(window.sessionStorage.getItem(SESSION_KEY) ?? "");
    expect(restored.conversations[0]?.messages).toHaveLength(100);
    expect(screen.getByText("Final retained question")).toBeInTheDocument();
    expect(screen.getByText("Final retained answer")).toBeInTheDocument();
  });

  it("retains a failed response in the last slot of a 98-message conversation", async () => {
    window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(seededConversation(98)));
    const fetcher = defaultFetch();
    const fallback = fetcher.getMockImplementation()!;
    fetcher.mockImplementation(async (input, init) => {
      if (String(input) === "/api/v1/chat") return jsonResponse({ error: { code: "chat_generation_failed" } }, 503);
      return fallback(input, init);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    const route = "/?mode=general&conversation=boundary-conversation";
    mount(route);
    await user.type(screen.getByRole("textbox", { name: "Message" }), "Question with failed answer");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("The local model could not complete this response.")).toBeInTheDocument();
    const saved = decodeSession(window.sessionStorage.getItem(SESSION_KEY) ?? "");
    expect(saved.conversations[0]?.messages).toHaveLength(100);
    cleanup();
    mount(route);
    expect(decodeSession(window.sessionStorage.getItem(SESSION_KEY) ?? "").conversations[0]?.messages).toHaveLength(100);
    expect(screen.getByText("The local model could not complete this response.")).toBeInTheDocument();
  });

  it.each([99, 100])("does not submit or corrupt a restored unfinished conversation at %i messages", async (count) => {
    window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(seededConversation(count, true)));
    const fetcher = defaultFetch();
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    const route = "/?mode=general&conversation=boundary-conversation";
    mount(route);
    const input = screen.getByRole("textbox", { name: "Message" });
    await user.type(input, "Keep this draft");
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
    expect(screen.getByText("This conversation has no room for another complete exchange. Start a new chat to continue.")).toBeInTheDocument();
    await user.keyboard("{Enter}");
    const saved = decodeSession(window.sessionStorage.getItem(SESSION_KEY) ?? "");
    expect(saved.conversations[0]?.messages).toHaveLength(count);
    expect(saved.conversations[0]?.question).toBe("Keep this draft");
    expect(fetcher.mock.calls.some(([url]) => String(url) === "/api/v1/chat")).toBe(false);
    cleanup();
    mount(route);
    expect(decodeSession(window.sessionStorage.getItem(SESSION_KEY) ?? "").conversations[0]?.messages).toHaveLength(count);
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Keep this draft");
  });

  it("rechecks known Ollama unavailability without retrying generation or losing the draft", async () => {
    let catalogCalls = 0;
    let resolveRecheck!: (response: Response) => void;
    const pendingRecheck = new Promise<Response>((resolve) => { resolveRecheck = resolve; });
    const fetcher = defaultFetch();
    const fallback = fetcher.getMockImplementation()!;
    fetcher.mockImplementation((input, init) => {
      if (String(input) === "/api/v1/chat/models") {
        catalogCalls += 1;
        if (catalogCalls === 2) return pendingRecheck;
        return Promise.resolve(jsonResponse({
          ...models, availability: "unavailable", configured_model_available: false, available_models: [], error_code: "ollama_unavailable",
        }));
      }
      if (String(input) === "/api/v1/chat") return Promise.resolve(jsonResponse({ mode: "general", answer: "Available after explicit retry", model: "gemma4:e2b" }));
      return fallback(input, init);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    mount();
    const input = await screen.findByRole("textbox", { name: "Message" });
    await user.type(input, "Keep my question while Ollama starts");
    expect(await screen.findByText("Can't reach the model. Start Ollama, then check again.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
    expect(fetcher.mock.calls.some(([url]) => String(url) === "/api/v1/chat")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Check again" }));
    await waitFor(() => expect(catalogCalls).toBe(2));
    expect(screen.getByRole("button", { name: "Checking…" })).toBeDisabled();
    await user.keyboard("{Enter}");
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(0);
    await act(async () => resolveRecheck(jsonResponse(models)));
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Keep my question while Ollama starts");
    expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled();
    expect(fetcher.mock.calls.some(([url]) => String(url) === "/api/v1/chat")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("Available after explicit retry")).toBeInTheDocument();
    expect(catalogCalls).toBe(2);
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(1);
  });

  it("does not automatically retry a failed General Chat generation", async () => {
    const fetcher = defaultFetch();
    const fallback = fetcher.getMockImplementation()!;
    fetcher.mockImplementation((input, init) => String(input) === "/api/v1/chat"
      ? Promise.resolve(jsonResponse({ error: { code: "chat_generation_failed" } }, 503))
      : fallback(input, init));
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    mount();
    await user.type(await screen.findByRole("textbox", { name: "Message" }), "One bounded attempt");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    expect(await screen.findByText("The local model could not complete this response.")).toBeInTheDocument();
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(1);
  });

  it("prevents duplicate sends and keeps a pending response in its conversation", async () => {
    let resolveChat!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => { resolveChat = resolve; });
    const fetcher = defaultFetch();
    fetcher.mockImplementation(async (input) => {
      if (String(input) === "/api/v1/chat") return pending;
      if (String(input) === "/health") return jsonResponse(health);
      if (String(input) === "/api/v1/runtime/models") return jsonResponse(runtime);
      if (String(input) === "/api/v1/chat/models") return jsonResponse(models);
      return jsonResponse({ error: { code: "not_found" } }, 404);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    const router = mount();
    await user.type(screen.getByRole("textbox", { name: "Message" }), "Wait for this response");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(1));
    const pendingTranscript = within(screen.getByRole("log", { name: "General Chat messages" }));
    expect(pendingTranscript.getByText("Wait for this response")).toBeVisible();
    expect(pendingTranscript.getByRole("status")).toHaveTextContent(/Waiting for the local model/);
    expect(screen.getByRole("textbox", { name: "Message" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
    const originalId = storedActiveConversationId();
    const originalUrl = `/?mode=general&conversation=${encodeURIComponent(originalId)}`;
    await expectMode(user, "Chat with PDFs", false);
    expect(screen.getByRole("button", { name: "New chat" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "New chat" }));
    await user.type(screen.getByRole("textbox", { name: "Message" }), "Draft in another conversation");
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
    await act(async () => { await router.navigate("/settings"); });
    await act(async () => {
      resolveChat(jsonResponse({ mode: "general", answer: "Late response", model: "gemma4:e2b" }));
      await pending;
    });
    await act(async () => { await router.navigate(originalUrl); });
    expect(new URLSearchParams(router.state.location.search).get("conversation")).toBe(originalId);
    const transcript = screen.getByRole("log", { name: "General Chat messages" });
    expect(within(transcript).getByText("Wait for this response")).toBeInTheDocument();
    expect(within(transcript).getByText("Late response")).toBeInTheDocument();
    await openConversations(user);
    await user.click(screen.getByRole("button", { name: "General Chat: Draft in another conversation" }));
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Draft in another conversation");
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(1);
  });

  it("does not attach a late pre-reload response to a restored browser session", async () => {
    let resolveChat!: (response: Response) => void;
    const pending = new Promise<Response>(resolve => { resolveChat = resolve; });
    const fallback = defaultFetch();
    const fetcher = vi.fn<typeof fetch>().mockImplementation((url, init) => String(url) === "/api/v1/chat" ? pending : fallback(url, init));
    vi.stubGlobal("fetch", fetcher); const user = userEvent.setup(); mount();
    await user.type(screen.getByRole("textbox", {name:"Message"}), "Request before reload");
    await user.click(screen.getByRole("button", {name:"Send message"}));
    cleanup(); mount();
    expect(within(screen.getByRole("log", { name: "General Chat messages" })).getByText("Request before reload")).toBeVisible();
    expect(screen.getByText(/previous request may still be processing/)).toBeVisible();
    await act(async () => { resolveChat(jsonResponse({mode:"general",model:"gemma4:e2b",answer:"Old browser response"})); await pending; });
    expect(screen.queryByText("Old browser response")).not.toBeInTheDocument();
    expect(fetcher.mock.calls.filter(([url]) => String(url) === "/api/v1/chat")).toHaveLength(1);
  });

  it("uses selected-index Ask evidence and authenticated image references in Document Chat", async () => {
    let resolveAsk!: (response: Response) => void;
    const pendingAsk = new Promise<Response>((resolve) => { resolveAsk = resolve; });
    window.localStorage.setItem("rag-pdf.general-chat-preferences", JSON.stringify({
      version: 1, selectedModel: "qwen2.5:3b", temperature: 1.2, maxOutputTokens: 128,
    }));
    const fetcher = defaultFetch();
    fetcher.mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/health") return jsonResponse(health);
      if (path === "/api/v1/runtime/models") return jsonResponse(runtime);
      if (path === "/api/v1/chat/models") return jsonResponse(models);
      if (path === "/api/v1/index/selection") return jsonResponse(selected);
      if (path === "/api/v1/ask") return pendingAsk;
      if (path === "/api/v1/ask/images/" + "a".repeat(32)) return new Response(new Uint8Array([1, 2, 3]), { headers: { "Content-Type": "image/png" } });
      if (path.startsWith("/bootstrap-api/v1/bootstrap/documents?") && init?.method !== "POST") {
        const query = new URL(path, "http://local.test").searchParams;
        const limit = Number(query.get("limit")); const offset = Number(query.get("offset"));
        return jsonResponse({
          inventory_status: "available", documents: [{ document_id: `doc_${"d".repeat(64)}`, relative_path: "demo.pdf", size_bytes: 512, sha256: "d".repeat(64) }],
          manifest_hash: "b".repeat(64), total: 1, limit, offset, complete: true, max_upload_bytes: 16 * 1024 * 1024, max_pages: 200,
        });
      }
      if (path.startsWith(`/bootstrap-api/v1/bootstrap/documents/doc_${"d".repeat(64)}/content?`)) {
        return jsonResponse({ error: { code: "document_unavailable" } }, 404);
      }
      return jsonResponse({ error: { code: "not_found" } }, 404);
    });
    const create = vi.fn(() => "blob:document-evidence");
    const revoke = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: create });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revoke });
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    vi.stubGlobal("fetch", fetcher);
    const router = mount("/?mode=document");
    const input = await screen.findByRole("textbox", { name: "Message" });
    await user.type(input, "What does the figure show?");
    await waitFor(() => expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled());
    await user.keyboard("{Enter}");
    const pendingTranscript = within(screen.getByRole("log", { name: "PDF conversation messages" }));
    expect(pendingTranscript.getByText("What does the figure show?")).toBeVisible();
    expect(pendingTranscript.getByRole("status")).toHaveTextContent(/Retrieving evidence and preparing an answer/);
    expect(screen.getByRole("textbox", { name: "Message" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Send message" })).toBeDisabled();
    await act(async () => {
      resolveAsk(jsonResponse(askAnswer));
      await pendingAsk;
    });
    await user.click(await screen.findByRole("button", { name: "Copy answer" }));
    expect(writeText).toHaveBeenCalledWith(askAnswer.answer);
    const citation = await screen.findByRole("button", { name: "Text source T1, page 2" });
    expect(citation).toHaveTextContent("[T1]");
    await user.click(citation);
    const sourcePopover = await screen.findByRole("region", { name: "Source T1" });
    expect(within(sourcePopover).getByText("The figure rises from left to right.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Source evidence" })).not.toBeInTheDocument();
    expect(await screen.findByRole("img", { name: "Chart evidence" })).toHaveAttribute("src", "blob:document-evidence");
    const imageCall = fetcher.mock.calls.find(([url]) => String(url).includes("/api/v1/ask/images/"));
    expect(imageCall).toBeDefined();
    expect(new Headers(imageCall?.[1]?.headers).has("Authorization")).toBe(false);
    const askCall = fetcher.mock.calls.find(([url]) => String(url) === "/api/v1/ask");
    expect(JSON.parse(String(askCall?.[1]?.body))).toEqual({ question: "What does the figure show?" });
    expect(fetcher.mock.calls.some(([url]) => String(url) === "/api/v1/chat")).toBe(false);
    await user.type(screen.getByRole("textbox", { name: "Message" }), "Draft while I inspect the source");
    await user.click(within(sourcePopover).getByRole("button", { name: "Open page 2" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/documents/view/doc_${"d".repeat(64)}`));
    expect(new URLSearchParams(router.state.location.search).get("manifest_hash")).toBe("b".repeat(64));
    expect(new URLSearchParams(router.state.location.search).get("page")).toBe("2");
    expect(await screen.findByRole("alert")).toHaveTextContent("The original PDF is no longer available");
    const sourceCall = fetcher.mock.calls.find(([url]) => String(url).startsWith("/bootstrap-api/v1/bootstrap/documents/") && String(url).includes("/content?"));
    expect(sourceCall?.[0]).toBe(`/bootstrap-api/v1/bootstrap/documents/doc_${"d".repeat(64)}/content?manifest_hash=${"b".repeat(64)}`);
    expect(new Headers(sourceCall?.[1]?.headers).has("Authorization")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Close PDF viewer" }));
    expect(await screen.findByRole("button", { name: "Text source T1, page 2" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("Draft while I inspect the source");
    expect(await screen.findByRole("region", { name: "Source T1" })).toBeVisible();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Text source T1, page 2" }));
    expect(await screen.findByRole("img", { name: "Chart evidence" })).toHaveAttribute("src", "blob:document-evidence");
    expect(fetcher.mock.calls.filter(([url]) => String(url).includes("/api/v1/ask/images/")).length).toBe(1);
    expect(revoke).not.toHaveBeenCalled();

    cleanup();
    expect(revoke).toHaveBeenCalledWith("blob:document-evidence");
    mount("/?mode=document");
    expect(await screen.findByText("The figure shows a steady rise [T1] [I1].")).toBeInTheDocument();
    expect(screen.getByText(/Source links expired when this tab was reloaded/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Source T1" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Text source T1, page 2" })).not.toBeInTheDocument();
  });

  it("saves installed model and generation preferences for the next General Chat request", async () => {
    const fetcher = defaultFetch();
    fetcher.mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/health") return jsonResponse(health);
      if (path === "/api/v1/runtime/models") return jsonResponse(runtime);
      if (path === "/api/v1/chat/models") return jsonResponse(models);
      if (path === "/api/v1/chat") {
        const body = JSON.parse(String(init?.body)) as { model?: string };
        return jsonResponse({ mode: "general", answer: "A local answer.", model: body.model });
      }
      return jsonResponse({ error: { code: "not_found" } }, 404);
    });
    vi.stubGlobal("fetch", fetcher);
    const user = userEvent.setup();
    const router = mount("/settings");
    await user.selectOptions(await screen.findByRole("combobox", { name: "Use this installed model" }), "qwen2.5:3b");
    fireEvent.change(screen.getByRole("slider", { name: "Temperature" }), { target: { value: "0.4" } });
    const tokenLimit = screen.getByRole("spinbutton", { name: "Maximum answer length" });
    await user.clear(tokenLimit);
    await user.type(tokenLimit, "768");
    expect(screen.queryByLabelText(/Thinking/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/context window/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save preferences" }));
    expect(await screen.findByText("Preferences saved in this browser.")).toBeInTheDocument();
    await router.navigate("/?mode=general");
    await user.type(await screen.findByRole("textbox", { name: "Message" }), "Hello");
    await user.keyboard("{Enter}");
    expect(await screen.findByText("A local answer.")).toBeInTheDocument();
    const call = fetcher.mock.calls.find(([url]) => String(url) === "/api/v1/chat");
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
      model: "qwen2.5:3b",
      generation: { temperature: 0.4, max_output_tokens: 768 },
    });
    expect(window.localStorage.getItem("rag-pdf.general-chat-preferences")).toContain("qwen2.5:3b");
  });

  it("resets a previously saved model that is no longer installed and reports the fallback", async () => {
    window.localStorage.setItem("rag-pdf.general-chat-preferences", JSON.stringify({
      version: 1, selectedModel: "removed:latest", temperature: 0.9, maxOutputTokens: 900,
    }));
    vi.stubGlobal("fetch", defaultFetch());
    mount("/settings");
    expect(await screen.findByText(/Saved model removed:latest is no longer installed/)).toHaveTextContent(/Using configured default gemma4:e2b/);
    await waitFor(() => {
      expect(screen.getByRole("combobox", { name: "Use this installed model" })).toHaveValue("gemma4:e2b");
      expect(window.localStorage.getItem("rag-pdf.general-chat-preferences")).toContain('"selectedModel":null');
    });
  });

  it("shows the unavailable Ollama state separately from an uninstalled default model", async () => {
    const fetcher = defaultFetch();
    fetcher.mockImplementation(async (input) => {
      if (String(input) === "/api/v1/chat/models") return jsonResponse({
        ...models, availability: "unavailable", configured_model_available: false, available_models: [], error_code: "ollama_unavailable",
      });
      if (String(input) === "/health") return jsonResponse(health);
      return jsonResponse({ error: { code: "not_found" } }, 404);
    });
    vi.stubGlobal("fetch", fetcher);
    mount("/settings");
    expect(await screen.findByText((_, element) => element?.tagName === "P" && element.textContent === "Ollama is unavailable. The configured default is gemma4:e2b; installed models cannot be confirmed right now.")).toBeInTheDocument();
    expect(screen.getByText(/configured default is/)).toHaveTextContent("gemma4:e2b");
    expect(screen.queryByRole("combobox", { name: "Use this installed model" })).not.toBeInTheDocument();
  });

  it("shows an invalid saved-record message and starts from safe defaults", async () => {
    window.localStorage.setItem("rag-pdf.general-chat-preferences", "{broken");
    vi.stubGlobal("fetch", defaultFetch());
    mount("/settings");
    expect(await screen.findByText(/Saved General Chat preferences were invalid/)).toBeInTheDocument();
    expect(screen.getByRole("slider", { name: "Temperature" })).toHaveValue("0.7");
    expect(screen.getByRole("spinbutton", { name: "Maximum answer length" })).toHaveValue(512);
    expect(window.localStorage.getItem("rag-pdf.general-chat-preferences")).toBeNull();
  });

  it("announces invalid answer limits and blocks saving until corrected", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", defaultFetch());
    mount("/settings");
    const tokenLimit = await screen.findByRole("spinbutton", { name: "Maximum answer length" });
    await user.clear(tokenLimit);
    await user.type(tokenLimit, "31");
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a whole number from 32 to 2048.");
    expect(screen.getByRole("button", { name: "Save preferences" })).toBeDisabled();
  });

  it("resets preferences from the keyboard and persists the General Chat defaults", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("fetch", defaultFetch());
    mount("/settings");
    const reset = await screen.findByRole("button", { name: "Reset to defaults" });
    reset.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByText("General Chat defaults restored and saved in this browser.")).toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem("rag-pdf.general-chat-preferences") ?? "null")).toEqual({
      version: 1, selectedModel: null, temperature: 0.7, maxOutputTokens: 512,
    });
  });

  it("closes the mobile navigation with Escape and restores focus", async () => {
    vi.stubGlobal("fetch", defaultFetch());
    const user = userEvent.setup();
    mount();
    const menu = screen.getByRole("button", { name: "Open navigation" });
    await user.click(menu);
    expect(menu).toHaveAttribute("aria-expanded", "true");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(menu).toHaveFocus());
    expect(menu).toHaveAttribute("aria-expanded", "false");
  });
});

function withinLinks(element: HTMLElement): string[] {
  return Array.from(element.querySelectorAll("a")).map((link) => link.textContent?.trim() ?? "");
}
