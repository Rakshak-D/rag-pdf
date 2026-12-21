# Local project storage

Both interfaces use the same local storage. The [paired browser](hosted.md) receives document content during use. Only the ordinary launcher serves the interface locally.

The source launcher defaults to the checkout. Packaged Windows uses `%LOCALAPPDATA%\RAG-PDF` for Library and State, independent of the installation path. Stop the engine before copying both together. Android uses private app storage. Uninstalling it can destroy local documents and keys.

The state database includes provider and model preferences and, on Windows, account-protected DPAPI blobs. A matching legacy slot file migrates at startup. Keep any remaining protected files with the backup. Protect backups like the originals. Restore the whole matching state with the same Windows account. Lost or previously overwritten credentials require replacement. Android preferences use Keystore encryption. Provider keys are separate for answers, embeddings and vision. Saving one does not grant access to another capability.

## Portable backups

Each platform has its own format. Without a password both formats are unencrypted. Choose a private local destination, keep the original installation and use only your own trusted files. File checks detect damage, not who created the file. Notes, PDF text and conversations may contain anything you typed. Provider credential stores, auth tokens, signing keys, consent and model weights are excluded. A metadata-only backup still includes extracted text.

### Optional password protection

Use a unique long passphrase and keep it separately. There is no reset. Desktop uses Web Crypto and Android uses the platform crypto provider. Each file starts with five ASCII bytes (`RAGB1` desktop, `RAGA1` Android), 16 random salt bytes and a 12-byte random nonce. PBKDF2-HMAC-SHA256 with 600,000 iterations derives a 256-bit key. AES-GCM authenticates the five-byte identifier as additional data and appends a 16-byte tag to the ciphertext. Choose a password when saving, then provide it at preview. An authentication failure produces no restored data. Keep the previous good archive if a save fails.

### Android to Android

1. Update the debug app in place using the same debug signer. If the system reports a signature conflict, stop. Keep all original data.
2. Stop active answers. Choose **Settings → Back up library → Include PDFs**, select private storage and wait for confirmation. Without PDFs the backup retains searchable text and metadata. Reimport byte-identical originals to reopen pages. The logical archive is limited to roughly 1 GiB with per-field and row limits. Password protection limits the logical backup to 16 MiB. Android stages ciphertext in private cache before opening the output. Choose a new file each time as a provider failure during the final copy can still leave a partial file. Old unencrypted format 1 remains readable. Format 2 adds bookmarks, decks, membership and review history.
3. Install the separately signed app alongside the debug app. In an empty profile choose **Settings → Restore library**. Compare the preview counts and confirm. Reopening the file verifies the approved digest. A populated database is refused. Failed imports roll back rows. An interruption may leave verified, content-addressed PDF copies which can be reused when retrying. Reading positions are applied after the database commit.
4. Check conversations, drafts, PDF page opening, saved answers, passages and study progress. Re-enter keys, configure settings and rebuild optional semantic indexes. Keep the debug install and a separate backup until a physical-device restore has been verified. No automatic merge, credential transfer or uninstall is performed.

### Desktop to desktop

For ordinary local use, open **Settings → Backup and restore**. Finish document imports and generations before saving a consistent snapshot. Select original PDFs if needed. The UI supports archives up to 128 MiB. Both platforms authenticate encrypted files in memory before restore. For larger libraries keep originals separately or use an unencrypted archive on an encrypted volume. The offline desktop tool handles unencrypted archives only. The engine reads committed SQLite state. Browser drafts are separate. Choose the file, verify the preview counts and select **Restore to new profile**. The installer and portable host share the same user data root. Choose the desired profile, close the app and reopen. Return to **Original** to switch back. The browser-only server reports a separate destination and requires an explicit restart with that profile's paths. Hosted pairing excludes these controls. Restoration starts in keyword mode with cloud processing paused. Neither platform merges data.

For larger unencrypted exports use the CLI. Stop the engine. From the checkout with the Python environment active, use an empty private directory for the destination. These examples use packaged Windows storage.

```powershell
$profileRoot = Join-Path $env:LOCALAPPDATA RAG-PDF
python -m backend.product.backup create private.zip --database "$profileRoot/State/rag-pdf.sqlite3" --library "$profileRoot/Library"
python -m backend.product.backup preview private.zip
python -m backend.product.backup restore private.zip --sha256 <digest-from-preview> --destination restored
```

For a source installation use the paths in Settings. Omit `--library` only if the matching PDF files are available separately. Copy those files into the new Library before opening it. The CLI requires the same schema, validates rows against a fresh database, rebuilds text-search triggers and publishes a new profile only after validation. It refuses existing destinations. Backups have a 4 GiB expanded limit and a 64 MiB record limit. Check free space first. To inspect the restore with the source engine set RAG_PDF_STATE_DIR and RAG_PDF_LIBRARY_DIR to absolute paths to the new State and Library folders. Start with keyword search. Reconfigure providers and verify data before any manual profile switch. Browser drafts and browser reading positions stay with the original browser. Preserve the previous profile separately. Never mix two sets of SQLite sidecar files.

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

## Python environments

Use `rag-env` as the normal project interpreter, or invoke the interpreter of your own virtual environment explicitly. Install `requirements.txt` for the application and `requirements/dev.txt` for its tests and tooling. The application uses Starlette and Uvicorn. FastAPI is not a dependency.

| Workload | Dependency source |
| --- | --- |
| Local product and Ollama client | `requirements.txt` |
| Product tests, Ruff and dependency audits | `requirements/dev.txt` |
| Optional BGE and OpenCLIP subprocess | A research interpreter with the matching model libraries and already cached weights |
| Historical research notebooks and Chroma jobs | `requirements/research.txt` and the historical `requirements/research-lock.txt` for its documented platform |

For a notebook, choose the research interpreter in your editor before executing any cells. The tracked notebooks use portable kernel metadata. Preserve their recorded settings and outputs. Windows users running the project locally can select `rag-env/Scripts/python.exe` when it has the research libraries installed.

The CUDA freeze and the CPU research lock describe different environments. Keep their pins intact for reproduction. A mixed product and CUDA development environment can differ from both historical snapshots. Check it with `python -m pip check`, confirm the intended Torch build and CUDA availability, and run research checks independently of product tests.

For an experiment that specifically needs CPU-lock parity, recreate a separate Python 3.10 environment using the command in `requirements/research-lock.txt`. Run that environment by its own interpreter. CPU parity does not require keeping a second interpreter installed for ordinary work, and this setup should leave a working CUDA environment intact.

Set `RAG_PDF_RESEARCH_PYTHON` to an absolute path to the research interpreter if it is kept separately. The product launches the optional embedding adapters in a subprocess. Set this variable to `off` for a product-only run. The usual launch does not serve the Chroma research APIs. The optional `--research` switch enables them.

On Windows, optionally dot-source `scripts/project-env.ps1` to route caches into the checkout for the current shell. Follow the [README](../../README.md) for installation and launch.

`.local-recovery/` holds owner-requested recovery checkpoints. It is git-ignored and must never be modified by the application or committed.
