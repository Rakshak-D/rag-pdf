# <img src="frontend/public/favicon.svg" width="34" alt=""> RAG-PDF V1

Ask a question across PDFs, open the cited page and check the highlighted passage. Keep the original, your notes and your search index on your device.

[GitHub Releases](https://github.com/Rakshak-D/rag-pdf/releases) · [Run from source](#run-from-source) · [Backup](#backup-and-recovery) · [License and source](#license)

Reading, keyword search and study work locally. Ask general questions without importing a PDF. Generating answers needs a model. On Windows choose local Ollama or a supported provider. The native Android app uses a configured cloud provider for answers.

## Install

**The stable build is not published.** Earlier releases may use different filenames. Look for the stable V1 assets below once signing and redistribution review are complete. The packaged apps need no programming tools.

| Platform | Choose | Getting started |
|---|---|---|
| Windows x64 | `RAG-PDF-Windows-x64-Setup.exe` or `RAG-PDF-Windows-x64.zip` | Install for your account or extract the whole ZIP and open RAG-PDF. Requires WebView2. Requires .NET Framework 4.8 and Windows 10 build 19041 or later. |
| Android 14+ | **`RAG-PDF-arm64.apk`** for ARM64 phones | Open the APK with the system installer. Physical ARM64 qualification is pending. |
| Browser | [Local setup](#run-from-source) or [hosted interface](https://rag-pdf-rakshak.vercel.app/) | Both need a local engine. [Pairing](docs/operations/hosted.md) is limited to local models. |

Compare the downloaded file’s SHA-256 with the release manifest. Current Windows builds are unsigned and Android evaluation APKs are debug-signed. Read the [compatibility and upgrade notes](docs/operations/v1-final.md) before replacing a build.

![A cited answer beside the highlighted original passage in RAG-PDF](docs/assets/evidence.png)

*Synthetic field notes and a simulated provider response. Check generated answers against the source. Try the [Orbit Field Notes sample](examples/demo/README.md).*

## Use your library

1. Set up answers in Settings and start typing, or import a PDF. Select **Keyword search only** for model-free indexing or choose an embedding model in Settings. A scanned file may need OCR first.
2. Select one or more documents. Search, ask a question or inspect a figure. Click a citation to see the source.
3. Save passages and answers to Notebook, review flashcards in Study or compare facts across documents.

<p><img src="docs/assets/equation.png" width="69%" alt="Technical answer with a matrix and equations"> <img src="docs/assets/android.png" width="23%" alt="Android citation sheet with source passage"></p>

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

### Ollama

Install Ollama separately for local answers. Start the service and choose an installed chat model in Settings. Model downloads are optional and can be large. Stop an app-managed instance from the app. A separately started service stays under your control. For reading without a service, choose keyword search.

## Backup and recovery

Use **Settings → Back up library** on Android. Keep your debug install through migration. On desktop, stop the engine and follow the [backup and restore instructions](docs/operations/local-storage.md) for a fresh profile. Backups are unencrypted and may contain document text even without PDF files.

### Troubleshooting

- **No answers** — check the selected provider, model access and connection. A model listing alone cannot verify generation.
- **Missing results** — check whether the PDF has selectable text. Use keyword search while rebuilding embeddings.
- **Pairing expired** — request a new code in the local terminal. Never share it.
- **Windows launch failed** — check WebView2, the .NET prerequisite and whether another instance is running. Leave system security checks enabled.

## Development and architecture

- `backend/product` handles local HTTP, PDF workers, SQLite, search and model adapters. Indexes include model identity and embedding recipe. A replacement is staged separately.
- `frontend/src/product` supplies the browser and Windows UI. `desktop` packages the engine with a WebView2 host. `android` uses native controls, shared design resources and an isolated PDF process.
- [Tests, fixtures and research](docs/operations/product-pr-ci.md) · [Developer API](docs/operations/developer-api.yaml) · [Android builds](docs/operations/android-design.md) · [Platform comparison](docs/operations/parity.md) · [Build and release](docs/operations/release.md)

### Testing and contributing

Install test dependencies with `python -m pip install -r requirements/dev.txt`. Run `python -m pytest tests/product`, `npm --prefix frontend test` and `npm --prefix frontend run typecheck`. Browser tests use a synthetic provider and the [pinned fixtures in CI](.github/workflows/product-pr-ci.yml). See the [release guide](docs/operations/release.md) for native builds. Use a topic branch and include regression tests, relevant screenshots and license provenance with a pull request. Keep credentials, private PDFs, generated packages and local state out of Git.

## License

RAG-PDF as a combined application is licensed under [GNU AGPL version 3 only](LICENSE) (SPDX `AGPL-3.0-only`), without warranty. The [existing MIT notice](LICENSE-MIT.txt) continues to apply to earlier MIT material. Dependencies, models and sample documents retain their own terms.

For a released build, open its matching tag on [GitHub Releases](https://github.com/Rakshak-D/rag-pdf/releases) and download **RAG-PDF-Source.zip** and **RAG-PDF-Notices.zip** beside the binaries. Check the revision in BUILD.json and the published SHA256SUMS.txt. These assets are planned for the stable release. For this evaluation the matching archives are in the local downloads/Compliance folder. [Redistribution status and build inputs](docs/operations/redistribution.md) explain outstanding checks.
