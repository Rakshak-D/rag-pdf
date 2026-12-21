# Development and research

## Test the checkout

Install `requirements/dev.txt` in the environment used for product tests. Run `python -m pytest tests/product` with that interpreter. In `frontend/`, run `npm ci`, `npm test`, `npm run typecheck`, and `npm run build`. Run `npm run test:e2e` with Chrome or Edge installed, or set `E2E_BROWSER=chromium` after `npx playwright install chromium`. For browser tests, set `PYTHON` to a different interpreter if your environment is elsewhere.

The [research benchmark](../../notebooks/research-benchmark-v3.json) and [evaluation runner](../architecture/evaluation-runner.md) document the test cases and scoring workflow. Compare runs using the same corpus, model versions and retrieval configuration. Historical scores do not measure the current SQLite application.

The original research pipeline uses BGE, OpenCLIP and ChromaDB, with hybrid retrieval and reranking. Its dependencies and historical locks are separate from the product install. Research commands and notebooks belong in a qualified research environment. The product can optionally expose locally cached BGE and OpenCLIP encoders through an isolated worker. Set `RAG_PDF_RESEARCH_PYTHON=off` to disable that worker. See the [environment guide](../operations/local-storage.md#python-environments) and [historical research architecture](../architecture/local-runtime.md).

<details>
<summary>Qualification limits and repeatable checks</summary>

The real-model acceptance script is `scripts/product_acceptance.py`. It uses disposable storage and installed Ollama models. Its comparison checks require the answer to attribute Curiosity's operating location and Hubble's Earth orbit to the correct missions and cite the corresponding documents. Review the recorded answers for additional factual claims. Stable grounding has not qualified, and the optional research stack has unresolved Chroma cold-read failures and dependency advisories.

The demonstration checks passed with the installed models and rehearsed questions. Compare can leave a supported power-source cell blank when the relation cannot be confirmed. Automatic picture search can miss a relevant figure below its relevance threshold, and a model can omit an inline citation even when the app returns the correct figure. Cold model loads also add latency to the first answer.

The deterministic browser suite uses a local Ollama stand-in. It verifies the interface and the evidence lifecycle independently of model quality.

</details>

### PDF test fixtures

Some backend and browser regressions and the real-model acceptance suite use the original NASA PDFs to preserve their page geometry and image content. For source distributions that supply these fixtures separately, obtain them from the original publisher and place them under `data/pdf/` with the filenames below. Verify the files with PowerShell's `Get-FileHash`. NASA's terms and any credits in the documents apply. CI reads the identical three documents from project commit 91afda267acc5a75c513d23590ec7462df108edd and verifies all three publisher hashes before running the suites.

| Local filename | Publisher source | SHA-256 |
| --- | --- | --- |
| `mars-science-laboratory.pdf` | [NASA Mars fact sheet](https://mars.nasa.gov/internal_resources/824/) | `2baee40744fc1c35b3ad015f8672a45710ac6bd9124a4041cfc0d7bfba4e10f6` |
| `highlights_of_hubbles_exploration_of_the_universe.pdf` | [NASA Hubble highlights](https://www.nasa.gov/wp-content/uploads/2017/01/highlights_of_hubbles_exploration_of_the_universe_0.pdf?emrc=712e38) | `48c868ae611dd61a998f78b7b6da3762ccd74d490487a2538458ff176e3fa47b` |
| `Voyager Grand Tour PDF.pdf` | [NASA Technical Reports Server record](https://ntrs.nasa.gov/citations/20170009181) | `b620fa483aafbf01104aaf0e433f1dd67d6de65fd881897cee9079e73de69c91` |


## Continuous integration

[Product checks](../../.github/workflows/product-pr-ci.yml) run on pull requests and pushes to main with read-only permissions. No production secrets, model downloads or paid APIs are required. The application job verifies local links, pinned Python dependencies, the NASA checksums above, product tests, and Chromium journeys with a local model stand-in. The frontend job checks the npm dependency graph, tests, types and production build. The research job uses synthetic cases for retrieval, ingestion, manifests, API contracts and model lifecycle.

To reproduce the research job, install `requirements/research-ci.txt` in an isolated Python 3.10 environment. Set `TIKTOKEN_CACHE_DIR` to a writable cache directory, then run `python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"` while online. Install the Pillow and CPU Torch pins from the backend job, then run all of tests/unit and the three integration modules in the workflow. This includes bootstrap tests. The independent application job runs all of tests/product, including consent, backup and evidence checks. The larger `requirements/research.txt` extends this environment for optional experiments. The dated research lock preserves historical results and contains old dependencies. Keep it out of production.

[Native checks](../../.github/workflows/native.yml) build Windows x64, verify debug and unsigned release APKs for both ABIs and run Android 14 and 15 emulator checks on pull requests and manual dispatch. Windows uses the hash-checked Tools.InnoSetup 6.4.3 NuGet archive. See the native workflow for the verified download and compiler command. Dispatch with prepare disabled to qualify without credentials. Only the [protected release procedure](v1-final.md#preparing-a-stable-release) uses signing secrets and write access.

## Ruff baseline debt

The [reviewed inventory](../../scripts/ruff-baseline.json) comes from commit c1cba315e8df4130f281fd95ba5794663eb30c9f with Ruff 0.17.5. Run `python scripts/check_ruff_baseline.py`. The comparator uses file, rule, message, normalized source context and count across backend and scripts. Review changes to the inventory alongside fixes. Passing this check means the project has no new findings. It still carries 164 recorded findings.
