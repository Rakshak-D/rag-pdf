# RAG-PDF interface

React 19 + TypeScript + Vite, with PDF.js 6 for the document viewer. There are two entry points:

| Entry | Source | Served at |
|---|---|---|
| RAG-PDF application | `index.html` → `src/product/` | `/` |
| Research workbench (legacy UI, unchanged) | `research.html` → `src/main.tsx` → `src/App.tsx`, `src/features/` | `/research/` (server started with `--research`) |

Requires Node.js 22.13+ or 24 (`engines` in `package.json`).

## Commands

```powershell
npm ci
npm test                 # all unit and component tests (application + research UI)
npm run typecheck
npm run build            # typecheck + production build into dist/ (served by the Python server)
npx playwright test --config playwright.product.config.ts   # browser journeys, see below
```

Users don't need any of this: `python scripts/start_local_app.py` builds `dist/` automatically when sources change.

## Development

Run the server, allowing the Vite origin, then start Vite on port 5174. It proxies `/api` to the server:

```powershell
$env:RAG_PDF_DEV_ORIGIN = "http://127.0.0.1:5174"; ..\.venv\Scripts\python -m backend.product
npm run dev
```

Set `RAG_PDF_DEV_API` if the server is not on `http://127.0.0.1:5173`.

## Application structure (`src/product/`)

| Path | Role |
|---|---|
| `api/` | Typed client for `/api/*`. Every state-changing request sends `X-RAG-PDF: 1`; NDJSON streams carry answers and model downloads. |
| `AppData.tsx` | The single owner of status, documents and conversations. It coalesces refreshes and polls only while a document is being prepared. |
| `chat/` | Unified chat: composer with attachments, streaming store (`streams.ts`, survives navigation), messages, safe Markdown with citations, source panel. |
| `library/` | Library screen. |
| `viewer/` | `PdfView` (continuous, lazily rendered pages, text layer, rotation-aware highlights) and the document screen. |
| `settings/` | Settings, first-run checklist, model install. |
| `styles/app.css` | Design tokens (light and dark) and all component styles. |
| `test/` | Component tests with a fetch router (`fakeServer.ts`). |

## Browser tests

| Suite | Runs | Command |
|---|---|---|
| `e2e/product/` | Against the real Python server and a deterministic Ollama stand-in (`tests/support/fake_ollama.py`). Both are started by the Playwright config. | `npx playwright test --config playwright.product.config.ts` |
| `e2e/highlight/`, `e2e/local-document-service/`, `e2e/authenticated-workflows.spec.ts` | Against the research UI. | Their own Playwright configs |

On Windows the installed Microsoft Edge is used by default; set `E2E_BROWSER=chromium` to use a Playwright-managed Chromium (stored in `frontend/.playwright/`). Real-model acceptance is `scripts/product_acceptance.py`.
