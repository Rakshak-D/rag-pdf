# <img src="frontend/public/favicon.svg" width="34" alt=""> RAG-PDF V1

Ask a question across PDFs, open the cited page and check the highlighted passage. Keep the original, your notes and your search index on your device.

## Install

**V1 is in evaluation.** [GitHub Releases](https://github.com/Rakshak-D/rag-pdf/releases) currently includes an earlier beta. Look for the stable V1 assets below once signing and redistribution review are complete. The packaged apps need no programming tools.

| Platform | Choose | Getting started |
|---|---|---|
| Windows x64 | `RAG-PDF-Setup.exe` or `RAG-PDF-Portable.zip` | Install for your account or extract the whole ZIP and open RAG-PDF. Requires WebView2. Tested on Windows 11 in an isolated host. |
| Android 14+ | **`RAG-PDF-arm64.apk`** for ARM64 phones | Open the APK with the system installer. Physical ARM64 qualification is pending. |
| Browser | [Local setup](#run-from-source) or [hosted interface](https://rag-pdf-rakshak.vercel.app/) | Both need a local engine. [Pairing](docs/operations/hosted.md) is limited to local models. |

Compare the downloaded file’s SHA-256 with the release manifest. Current Windows builds are unsigned and Android evaluation APKs are debug-signed. Read the [compatibility and upgrade notes](docs/operations/v1-final.md) before replacing a build.

![A cited answer beside the highlighted original passage in RAG-PDF](examples/demo/reader.png)

*An answer from Gemma 4 E2B using the [Orbit Field Notes sample](examples/demo/README.md). Always check generated answers against the source.*

## Use your library

1. Import a PDF. Select **Keyword search only** for model-free indexing or choose an embedding model in Settings. A scanned file may need OCR first.
2. Select one or more documents. Search, ask a question or inspect a figure. Click a citation to see the source.
3. Save passages and answers to Notebook, review flashcards in Study or compare facts across documents.

<p><img src="examples/demo/library.png" width="69%" alt="Selecting documents for a new question"> <img src="examples/demo/android.png" width="23%" alt="Android citation sheet with source passage"></p>

### Models and privacy

On desktop, use [Ollama](https://ollama.com) or configure Gemini, Groq, xAI, OpenAI, Anthropic, OpenRouter or an operator-approved compatible endpoint. Select the provider, enter a key and model ID, then save. Returning to a provider restores its model. Blank keys retain the saved credential. Removing a key takes explicit confirmation. Model listing checks discovery only.

The engine keeps separate answer, embedding and vision settings. Windows protects keys with DPAPI. Other desktop operating systems keep keys for the engine session. Standalone Android uses Keystore and its own library. [Start a chat without a PDF](docs/operations/android-design.md), attach documents as needed and return through conversation history. No credentials sync across devices.

Cloud requests may send questions, history, excerpts, figures or the full indexed text and may incur charges. Keep all capabilities local for private documents. A paired hosted page can read the documents you open. See [storage and recovery](docs/operations/local-storage.md) and [provider evidence](docs/operations/v1-review.md).

<a name="quick-start"></a>

## Run from source

Use Python 3.10–3.13 and Node.js 22.13+ or 24. From the repository root, create a virtual environment and activate it with the command for your shell.

```sh
python -m venv rag-env
# PowerShell
.\rag-env\Scripts\Activate.ps1
# POSIX shell
. rag-env/bin/activate
```

```sh
python -m pip install -r requirements.txt
npm --prefix frontend ci
python scripts/start_local_app.py
```

Open <http://127.0.0.1:5173>. Stop with Ctrl+C. For optional CPU search, install `requirements/compact.txt` and choose a download in Settings. The application does not require PyTorch or CUDA.

## Development and architecture

- `backend/product` handles local HTTP, PDF workers, SQLite, search and model adapters. Indexes include model identity and embedding recipe. A replacement is staged separately.
- `frontend/src/product` supplies the browser and Windows UI. `desktop` packages the engine with a WebView2 host. `android` uses native controls, shared design resources and an isolated PDF process.
- [Tests, fixtures and research](docs/operations/product-pr-ci.md) · [Developer API](docs/operations/developer-api.yaml) · [Android builds](docs/operations/android-design.md) · [Build and release](docs/operations/v1-final.md)

## License

RAG-PDF code is [MIT licensed](LICENSE). Dependencies, models and sample documents have separate terms. **Public binary distribution is on hold** pending [redistribution review](docs/operations/redistribution.md).
