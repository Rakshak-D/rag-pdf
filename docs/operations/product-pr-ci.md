# Product pull request CI

Product pytest includes pairing boundary tests. Browser CI exercises same-origin mode with a deterministic model. [Hosted acceptance](hosted.md) requires a separate production browser run.

`.github/workflows/product-pr-ci.yml` runs on every pull request targeting
`main` and on pushes to `main`. It has no path filters, uses read-only repository permissions, and does
not require Ollama, models, a GPU, credentials, or deployment services.

The Ubuntu jobs use Python 3.10.22 and Node.js 22.23.4. Frontend dependencies
are installed from the committed lockfile with `npm ci`. The backend installs
the pinned lightweight set in `scripts/requirements-browser-ci.txt` and the
exact Ruff pin in `scripts/requirements-product-ci.txt`.

The backend contract job runs these modules:

- `tests/unit/test_api_schemas.py`
- `tests/unit/test_bm25.py`
- `tests/unit/test_context_contracts.py`
- `tests/unit/test_fusion_engine.py`
- `tests/unit/test_index_inventory.py`
- `tests/unit/test_index_writer_lease.py`
- `tests/unit/test_ingestion_chunking.py`
- `tests/unit/test_manifest.py`
- `tests/unit/test_model_lifecycle.py`
- `tests/unit/test_paths_and_fingerprint.py`
- `tests/unit/test_retrieval_contracts.py`
- `tests/unit/test_run_plans.py`
- `tests/unit/test_general_chat.py`
- `tests/unit/test_generation_contracts.py`
- `tests/unit/test_mode_aware_retrieval.py`
- `tests/unit/test_remediation_phase2.py`
- `tests/integration/test_chroma_store.py`
- `tests/integration/test_ask_api.py`
- `tests/integration/test_general_chat_api.py`

This deterministic baseline covers API contracts, lexical
retrieval, fusion, ingestion/chunking, source and index contracts, manifests,
fingerprints, leases, run plans, resource/model lifecycle decisions, and
authenticated General Chat request/failure contracts. Its fixtures use
synthetic inputs, temporary directories, or fakes. The added
General Chat service and authenticated API tests use fake Ollama clients; the
generation-contract tests use deterministic generation failures. They verify
request and failure contracts. They do not verify genuine Ollama inference or
real Document Chat generation. The selection does not load models or call
Ollama.

Research suite coverage outside this selection includes broader pipeline integration,
research and evaluation scenarios, model/embedding/reranking implementations,
image and database workflows, process and platform-specific behavior, and
other specialized contracts. This exclusion is a scope statement, not a claim
that those tests fail or are unnecessary. They remain available for their
appropriate dedicated environments and workflows.

The **Frontend tests, typecheck and production build** job runs the complete
deterministic Vitest suite, `npm run typecheck`, and `npm run build` using the
committed lockfile. Together with the application job (which runs the browser
journeys) and the backend job, this is the three-job product PR gate:

- **RAG-PDF application** runs the application backend tests, the dependency
  audit, the production build and the Playwright browser journeys
  (`playwright.product.config.ts`) against the real server and a deterministic
  model stand-in: upload, cited answers and the original page with its
  highlight, reading and highlighting, the notebook, search, flashcards, a
  comparison table, automatic conversation titles, phone layout and idle
  behaviour.
- **Backend tests and Python static analysis** runs the selected pytest
  modules, Ruff comparator tests, and the pinned Ruff baseline check described
  above.
- **Frontend tests, typecheck and production build** runs the frontend checks
  described above.

The current browser suite covers local PDF upload and rendering, keyboard
citation navigation and dismissal, zoom and rotated pages, and persisted chat
and PDF access while model status is pending. It checks that the local
Library API serves the app and rejects a foreign origin. The former hosted
launcher, authentication UI and workbench routes were retired. The research
API remains covered by `tests/product/test_research_mode.py` and the research
test suites. The application CI job obtains any missing NASA test fixtures
from their publishers and checks the pinned hashes before running tests.

Before backend pytest, CI sets `TIKTOKEN_CACHE_DIR` to a temporary job-local
cache and prepares the `cl100k_base` tokenizer data using pinned
`tiktoken==0.12.0`. The package validates the downloaded asset against its
embedded checksum. Dependency installation and tokenizer setup may require
network access. The M9-C1 qualification demonstrated that pytest can run
offline after the cache is prepared. GitHub Actions does not enforce network
isolation for the backend pytest step, so this is qualification evidence rather
than a CI network-sandbox guarantee. M9-C0's dated audit describes the coverage
that existed at that audit commit; this current operations guide describes the
expanded post-M9-C1 selection.

Ruff checks `backend/` and `scripts/` with the Python 3.10 target and the
`E4`, `E7`, `E9`, and `F` rule families for import, syntax, statement, and
common name/undefined-name errors. Frontend TypeScript checking is the frontend
static-analysis gate; this milestone does not add a separate lint framework.

## Ruff baseline debt

The unchanged product base `c1cba315e8df4130f281fd95ba5794663eb30c9f`, scanned
with Ruff 0.17.5, is the provenance for the reviewed baseline.

The auditable per-finding inventory is [`scripts/ruff-baseline.json`](../../scripts/ruff-baseline.json).
It records each repository-relative path, rule, diagnostic message, source
context fingerprint, occurrence count, and original location, along with the
source commit and exact Ruff configuration. The baseline was generated from an
archive of that unchanged commit, not from the CI branch.

The CI lint step runs focused comparator tests and
[`scripts/check_ruff_baseline.py`](../../scripts/check_ruff_baseline.py). The
comparator executes the pinned Ruff version over all of `backend/` and
`scripts/`, then compares a multiset keyed by path, rule, message, and a SHA-256
fingerprint of normalized source context. Line numbers are retained for review
but are not used as identity. A new finding or an increased occurrence count
fails CI. A removed or changed finding is reported and also requires a reviewed
baseline reconciliation; it cannot silently replace another old finding.

A future lint cleanup should fix source findings in its separately authorized
code change, regenerate the baseline from the reviewed parent commit with the
pinned Ruff version, inspect the exact reduction, and update the provenance and
inventory in the same review. Do not manually edit diagnostic records or
weaken the configured scope/rules.

A green lint check means the reviewed baseline still accounts for the Ruff
findings. The recorded findings remain visible debt until fixed and reconciled.
The current browser job runs the local product interface. The hosted workbench
workflow is retired. Live Ollama qualification is separate from the CI gate.

To reproduce the backend checks from the repository root in an isolated Python
environment, install both requirement files, prepare `cl100k_base` in a
temporary `TIKTOKEN_CACHE_DIR`, and run the pytest modules above followed by
the comparator tests and baseline check. Setup may access the network; after the
tokenizer cache is prepared, the original qualification ran pytest with networking
disabled. The GitHub Actions backend pytest step itself is not network-isolated.

```sh
python -m unittest discover -s scripts/tests -p test_ruff_baseline.py -v
python scripts/check_ruff_baseline.py
```

From `frontend/`, reproduce the frontend checks with:

```sh
npm ci --ignore-scripts --no-audit --no-fund
npm test -- --reporter=dot
npm run typecheck
npm run build
```
