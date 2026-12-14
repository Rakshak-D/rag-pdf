# RAG-PDF

RAG-PDF is an experimental local-first multimodal RAG application for PDFs. Ask questions about one paper or compare several, then open a citation on the original page. The Library, Notebook, conversations and search indexes stay on the machine. Ollama runs the models locally.

**Release status:** Experimental beta for local startup and retrieval. Cross-document answers can be incomplete or abstain even when retrieval found the relevant passages. The model can also attach a fact to the wrong subject. Read the cited passage before relying on an answer.

[Quick start](#quick-start) · [Reading and chat](#reading-and-chat) · [Architecture](#architecture) · [Development and research](#development-and-research)

![RAG-PDF showing a cited answer beside the highlighted passage in Orbit Field Notes](examples/demo/reader.png)

*The running app with the synthetic Orbit Field Notes fixture and a deterministic test model.*

## Quick start

You need Python 3.10–3.13 and Node.js 22.13+ or 24. Install [Ollama](https://ollama.com) for indexing and chat. The Library and saved material remain available without a running model. The core Python install does not require PyTorch or CUDA.

**Windows (PowerShell)**

```powershell
python -m venv rag-env
.\rag-env\Scripts\python.exe -m pip install -r requirements.txt
.\rag-env\Scripts\python.exe scripts\start_local_app.py
```

**macOS or Linux**

```bash
python3 -m venv rag-env
./rag-env/bin/python -m pip install -r requirements.txt
./rag-env/bin/python scripts/start_local_app.py
```

The launcher builds the web interface and opens <http://127.0.0.1:5173> once the server is listening. Use `--no-browser` to keep it in the terminal or `--port 5180` if the default port is occupied. Stop it with Ctrl+C or, on Windows, Ctrl+Break. A graceful stop saves partial answers and leaves Ollama running independently. Any virtual environment name works when you invoke its interpreter explicitly. Platform coverage varies by test suite. The recent interactive qualification used Windows, and product CI targets Linux.

Start Ollama and choose installed models in Settings. For the demonstration setup, use **Automatic** search with **Nomic Embed Text** for passages and **EmbeddingGemma 2** (`embeddinggemma-2:740m`) installed for pictures. **Text only** is a lower-resource fallback. To switch back, select **Use Automatic** in Settings under Search. Gemma 4 E2B was used for document chat and LFM3-VL was tested for visual questions. Model capability and grounding vary with the installed Ollama runtime. The project does not download weights during installation.

## Reading and chat

Open a PDF from the Library, select a passage or draw around a figure, and ask about the selection. Selections can be collected across pages for a single question. The reader supports zoom, outlines, and highlighting. A citation returns to its original document, page and region. Try the synthetic [Orbit Field Notes](examples/demo/Orbit_Field_Notes.pdf) and ask how much power the solar panel produced.

Ordinary document chat can surface related original figures without an explicit image request. A **related, not examined** figure was retrieved for the reader. An examined figure was supplied to a vision model. Both retain source coordinates. A figure displayed beside an answer does not by itself support the answer's claims.

Keep passages and figures in **Notebook**, practise source-linked cards in **Study**, and organise facts by document in **Compare**. Compare's **Extracted** and **Needs review** labels describe the evidence available for a cell. You can correct values manually. Personal memory is opt-in and can be edited or removed in Settings.

## Architecture

```mermaid
flowchart LR
    PDF[Local PDF] --> Worker[Restricted PDF extraction and rendering]
    Worker --> Passages[Page passages and captions]
    Worker --> Pixels[Rendered figure regions]
    Passages --> Text[Passage encoder]
    Pixels --> Visual[Visual encoder and shared-space check]
    Text --> SQLite[(Local SQLite)]
    Visual --> SQLite
    SQLite --> Search[Keyword and compatible vector retrieval]
    Search --> Evidence[Evidence with document, page and region]
    Evidence --> Ollama[Local Ollama generation]
    Evidence --> Reader[Original PDF and related figures]
    Ollama --> Reader
```

- **Automatic** keeps the passage model and selects a calibrated visual model when available. Passage indexing can complete while the picture provider qualifies.
- **One model** uses a qualified shared visual and text space. **Two models** uses separate passage and visual encoders. **Text only** finds pictures through captions and nearby text.
- Index identities include the model digest, dimensions and embedding recipe. Retrieval compares vectors within compatible spaces. An index replacement is built alongside the active index and switched transactionally.

The [local storage guide](docs/operations/local-storage.md) explains libraries, backups and override paths. Restricted PDF workers and loopback request checks limit exposure. The app is intended for use on a user's own machine.

See [Windows desktop readiness](docs/operations/desktop-readiness.md) for the standalone-window and packaging options.

## Privacy and storage

Uploaded PDFs live in `data/library/`. The SQLite database in `.local-state/app/` holds conversations, notes, settings and indexes. Back up both directories together with the app stopped. Git ignores them. Anyone with access to those files can read private material. Keep the server on loopback and use a trusted local Ollama instance. Generation sends selected text and, for visual questions, image regions to the model service.

## Development and research

Install `requirements-dev.txt` in the environment used for product tests. Run `python -m pytest tests/product` with that interpreter. In `frontend/`, run `npm ci`, `npm test`, `npm run typecheck`, and `npm run build`. The [CI guide](docs/operations/product-pr-ci.md) covers browser tests and the test matrix. For browser tests, set `PYTHON` to a different interpreter if your environment is elsewhere.

The [research benchmark](notebooks/research-benchmark-v3.json) and [evaluation runner](docs/architecture/evaluation-runner.md) document the test cases and scoring workflow. Compare runs using the same corpus, model versions and retrieval configuration. Historical scores do not measure the current SQLite application.

The original research pipeline uses BGE, OpenCLIP and ChromaDB, with hybrid retrieval and reranking. Its dependencies and historical locks are separate from the product install. Research commands and notebooks belong in a qualified research environment. The product can optionally expose locally cached BGE and OpenCLIP encoders through an isolated worker. Set `RAG_PDF_RESEARCH_PYTHON=off` to disable that worker. See the [environment guide](docs/operations/local-storage.md#python-environments) and [historical research architecture](docs/architecture/local-runtime.md).

<details>
<summary>Qualification limits and repeatable checks</summary>

The real-model acceptance script is `scripts/product_acceptance.py`. It uses disposable storage and installed Ollama models. Its comparison checks require the answer to attribute Curiosity's operating location and Hubble's Earth orbit to the correct missions and cite the corresponding documents. Review the recorded answers for additional factual claims. Stable grounding has not qualified, and the optional research stack has unresolved Chroma cold-read failures and dependency advisories.

The demonstration checks passed with the installed models and rehearsed questions. Compare can leave a supported power-source cell blank when the relation cannot be confirmed. Automatic picture search can miss a relevant figure below its relevance threshold, and a model can omit an inline citation even when the app returns the correct figure. Cold model loads also add latency to the first answer.

The deterministic browser suite uses a local Ollama stand-in. It verifies the interface and the evidence lifecycle independently of model quality.

</details>

### PDF test fixtures

Some backend and browser regressions and the real-model acceptance suite use the original NASA PDFs to preserve their page geometry and image content. For source distributions that supply these fixtures separately, obtain them from the original publisher and place them under `data/pdf/` with the filenames below. Verify the files with PowerShell's `Get-FileHash`. NASA's terms and any credits in the documents apply.

| Local filename | Publisher source | SHA-256 |
| --- | --- | --- |
| `mars-science-laboratory.pdf` | [NASA Mars fact sheet](https://mars.nasa.gov/internal_resources/824/) | `2baee40744fc1c35b3ad015f8672a45710ac6bd9124a4041cfc0d7bfba4e10f6` |
| `highlights_of_hubbles_exploration_of_the_universe.pdf` | [NASA Hubble highlights](https://www.nasa.gov/wp-content/uploads/2017/01/highlights_of_hubbles_exploration_of_the_universe_0.pdf?emrc=712e38) | `48c868ae611dd61a998f78b7b6da3762ccd74d490487a2538458ff176e3fa47b` |
| `Voyager Grand Tour PDF.pdf` | [NASA Technical Reports Server record](https://ntrs.nasa.gov/citations/20170009181) | `b620fa483aafbf01104aaf0e433f1dd67d6de65fd881897cee9079e73de69c91` |

## License

Project code is [MIT-licensed](LICENSE). Third-party document fixtures retain their own terms.
