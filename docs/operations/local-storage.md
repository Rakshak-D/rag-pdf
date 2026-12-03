# Local project storage

RAG-PDF keeps its data, caches and temporary files inside the checkout. Paths are derived from the code's own location, never from a machine-specific absolute path.

## Application (RAG-PDF)

| Purpose | Location | Owner and lifecycle |
|---|---|---|
| Your PDFs | `data/library/<sha256>.pdf` | Written on upload; removed only when you remove the document. Names are content hashes, so a re-upload never creates a copy. |
| Documents, passages, vectors, full-text index, conversations, settings | `.local-state/app/rag-pdf.sqlite3` (plus `-wal`/`-shm`) | One SQLite database. Removing a document deletes its passages, vectors and index entries in the same transaction. |
| Upload and extraction scratch | `.local-temp/app/upload-*`, `.local-temp/app/extract-*` | Created per operation and deleted when it ends, including on failure. Leftovers from a crash are removed at the next start; nothing else in the folder is touched. |
| Caches | `.local-cache/` (pip, npm, pycache, pytest) | Set by `scripts/start_local_app.py` and `scripts/project-env.ps1`. Safe to delete. |
| Interface build | `frontend/dist/` | Rebuilt by the launcher when sources change. |
| Browser binaries and test output | `frontend/.playwright/`, `.local-temp/e2e-product-*`, `.local-temp/acceptance-*` | Only created by tests. |
| Models | Ollama's own model store | Managed by Ollama; RAG-PDF never copies or downloads weights itself, except when you ask it to install a model through Ollama. |

Override with `RAG_PDF_LIBRARY_DIR`, `RAG_PDF_STATE_DIR` and `RAG_PDF_TEMP_DIR`. These must be absolute paths that don't overlap.

## Research workbench (`--research`)

| Purpose | Location |
|---|---|
| Research source PDFs | `data/research-library/` (separate from your Library) |
| Fingerprinted Chroma indexes and build reports | `data/indexes/` |
| Catalog, jobs, artifacts, bootstrap state | `.local-state/` (root, `artifacts/`, `bootstrap/`) |
| Protected research inputs and historical results | `data/pdf/`, `data/database/`, `data/results/`, `data/retrieval_results/`, `data/model_comparison/`, `notebooks/` |

The application never reads or writes the research locations, and the research workbench never reads the application database. Existing schema 1 and schema 2 research indexes and historical results are left untouched.

## Setup

```powershell
. .\scripts\project-env.ps1      # optional: project-local caches in the current shell
python -m venv rag-env
rag-env\Scripts\python -m pip install -r requirements.txt
rag-env\Scripts\python scripts\start_local_app.py
```

`.local-recovery/` holds owner-requested recovery checkpoints. It is git-ignored and must never be modified by the application or committed.
