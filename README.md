# RAG-PDF

RAG-PDF is a private, local document assistant. Chat with a local model, attach PDFs to a conversation, and get answers grounded in those documents. Every claim is cited, and each citation opens the original page with the passage highlighted. Documents, conversations and models stay on your computer.

- **One chat for everything.** Without attachments you get a general answer, clearly labelled as such. With PDFs attached, answers come only from those documents. If they don't cover the question, it says so instead of improvising.
- **Add PDFs anywhere.** Upload from the chat box or the Library. Each PDF is read, indexed and ready in seconds, automatically. There are no index builds or settings to manage.
- **Check the evidence.** Numbered citations open the source beside the conversation, with the cited passage highlighted on the original page. The full document view also has a reading-order text mode for screen readers.
- **Compare documents.** Attach several PDFs and retrieval gathers evidence from each one.

## Requirements

| | |
|---|---|
| Python | 3.10 – 3.13 |
| Node.js | 22.13+ or 24 (used once, to build the interface) |
| [Ollama](https://ollama.com) | running locally, with one chat model and one embedding model |

RAG-PDF needs no PyTorch or CUDA install. Ollama runs the models and uses your GPU when one is available.

## Install and start

Windows (PowerShell), from the checkout:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python scripts\start_local_app.py
```

macOS / Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/start_local_app.py
```

The launcher builds the interface on first run (and whenever it changes), starts the server on <http://127.0.0.1:5173> and opens your browser. Stop it with **Ctrl+C**. Use `--port 5180` for another port, or `--no-browser` to skip opening the browser.

### First run

If something is missing, the chat screen shows a short checklist with a one-click install for each item:

- a **chat model** writes answers. Any installed Ollama chat model works; RAG-PDF picks the most capable one that fits a laptop. `gemma3:4b` is a good start.
- a **search model** finds passages. `nomic-embed-text` (274 MB) is recommended.

You can also install them yourself with `ollama pull nomic-embed-text`. Everything is changeable later in **Settings**.

## Using RAG-PDF

1. **Ask anything** in a new chat, or click the paperclip to **upload a PDF** or **choose from your library**.
2. Attached documents show their preparation status in the chat box. Ask as soon as they're ready; if you ask earlier, RAG-PDF tells you which documents it couldn't search yet.
3. Click a citation number, or a passage under the answer, to see it highlighted on the original page. **Open full document** shows the whole PDF.
4. The **Library** lists every document, with search, drag-and-drop upload, rename, retry and remove. Select several documents and choose **Ask about N documents** to start a conversation with them.
5. Conversations are saved. Rename or delete them from the **…** menu.

Password-protected PDFs, unreadable files and scanned pages without a text layer are explained in plain language. Scanned documents can be viewed, but their text cannot be searched.

## Where your data lives

| What | Where |
|---|---|
| Your PDFs (stored by content hash) | `data/library/` |
| Conversations, passages, search index, settings | `.local-state/app/rag-pdf.sqlite3` |
| Temporary files (cleaned automatically) | `.local-temp/app/` |
| Caches (pip, npm, browsers for tests) | `.local-cache/`, `frontend/.playwright/` |

Set `RAG_PDF_LIBRARY_DIR`, `RAG_PDF_STATE_DIR` or `RAG_PDF_OLLAMA_URL` to change these. Files in the library folder that no longer belong to a document (for example after a removal while the PDF was open) are cleaned up at the next start; other files there are never touched. Ollama's own model store is managed by Ollama. See [docs/operations/local-storage.md](docs/operations/local-storage.md).

## Hardware

The server itself holds no model weights: measured after a full workload, it used 68 MB of working memory and 115 MB committed. Model memory is managed by Ollama, which loads a model when needed and unloads it after **Keep model loaded** (Settings). Measured on a laptop with 16 GB RAM and an RTX 3050 (6 GB):

| Measurement | Result |
|---|---|
| Embedding a document | about 100 passages/s (`nomic-embed-text`) |
| A 4-page PDF | ready in about 3 s |
| `gemma4:e2b` answers | about 64 tokens/s, fully on the GPU |

If a model doesn't fit in free memory, RAG-PDF says so and suggests a smaller model. Lowering **Model memory (context)** in Settings also reduces memory use. See [docs/product/OVERHAUL-REPORT.md](docs/product/OVERHAUL-REPORT.md) for the full measurements.

## Security

The server listens on `127.0.0.1` only. It rejects requests addressed to another host (DNS rebinding) and requests from other websites (Origin and `Sec-Fetch-Site` checks plus a required client header). PDFs are parsed in a separate process with a memory limit and deadline. On Windows the reader requires a restricted Low-integrity token and a Job Object that prevents child processes. Parsing is refused if those protections cannot be set up. The reader can still read files the account is allowed to read and make network connections. Each answer has a time limit (10 minutes, `RAG_PDF_ANSWER_TIMEOUT` in seconds); stopping an answer, or stopping the server with Ctrl+C, keeps what was written so far. Model output is rendered as text, never as HTML.

## Research workbench

The original research pipeline, notebooks, benchmark v3, historical results and the evaluation workbench (RunPlans, fingerprinted Chroma indexes, evaluation and ablation jobs) are preserved unchanged. To use the workbench, install the research dependencies and start with `--research`:

```powershell
.venv\Scripts\python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.5.1+cpu torchvision==0.20.1+cpu
.venv\Scripts\python -m pip install -r requirements-research.txt
.venv\Scripts\python scripts\start_local_app.py --research
```

For the exact environment the research tests were verified in, install `requirements-research-lock.txt` instead (see the instructions at the top of that file). It opens at <http://127.0.0.1:5173/research/>. Research indexes and reports keep their historical locations (`data/indexes/`, `.local-state/`). Research source PDFs go in `data/research-library/`, separate from your Library. See [notebooks/](notebooks/) and [docs/architecture/](docs/architecture/) for the research design.

## Development

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest tests\product           # application backend
cd frontend; npm ci; npm test; npm run build             # interface unit tests and build
npx playwright test --config playwright.product.config.ts  # browser journeys (uses installed Edge/Chromium)
..\.venv\Scripts\python ..\scripts\product_acceptance.py   # real-model acceptance with your Ollama
```

For live interface development, run the server (`python -m backend.product`) with `RAG_PDF_DEV_ORIGIN=http://127.0.0.1:5174`, then `npm run dev` in `frontend/`.

The [overhaul report](docs/product/OVERHAUL-REPORT.md) and [issue ledger](docs/product/ISSUE-LEDGER.md) describe the architecture, the issues fixed and the verification evidence.

## License

MIT. See [LICENSE](LICENSE).
