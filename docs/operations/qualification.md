# RAG-PDF initial engineering checkpoint

See the [subsequent V1 review](v1-review.md) for current features, installation, artifacts and limitations. This record describes the earlier checkpoint.

Windows checkout, 18 December 2026. Started on clean main at 4ebacc1. No release, tag, installer signing or deployment. Release decision **hold**.

## Scope and decisions

The initial inventory covered Git history, tracked files, manifests and CI. Focused review followed the product routes through storage, settings, ingestion, retrieval, chat, study, comparisons, pairing and the React screens. This was not a line-by-line audit of the entire repository or an independent third-party review. The historical workbench and notebooks remain separate. Punctum's local build notes and architecture informed the separation of emulator tests, build checks and release signing.

* Keep the Starlette/SQLite service, existing PDF sandbox, page geometry, FTS5, dense-space checks, fusion and citation mapping. The research dependencies and weights are excluded from the Windows build. Existing passages already feed FTS. Keyword mode now marks new documents ready after extraction and skips embedding requests for passage search. It retains existing vectors and the selected embedding model. Switch it off to resume vector builds. No new schema or bulk conversion.
* Keep local chat and figure models independent. Generation uses a separate provider selection, never part of embedding identity. Cloud requests use a fixed provider origin with environment proxies and redirects off, no automatic retries or paid validation. A provider change invalidates pending cloud references to the previous model. Cloud model lists are for selection only. No capability, price or permission is inferred. Save a model ID manually if discovery fails.
* Local cloud settings live in the application process. Windows stores a user-bound DPAPI blob alongside the database. Other systems keep the key only for the engine session. A missing key leaves the cloud selection disabled until replaced. Choose Ollama and **Remove key and use Ollama** to clear it. Existing requests may still finish. Revoke compromised keys at the provider. The paired launcher forces local-only inference and blocks generation configuration and runtime management routes.
* The Windows host uses WebView2 and an embedded interpreter so the restricted worker can still launch a real Python executable. A per-launch secret passes over a private pipe and is injected into requests to the exact loopback origin. No JavaScript bridge. A mutex and exclusive bind reject concurrent starts. Closing the input pipe requests shutdown. The fixed port is 5197. The runtime controller only starts the standard Windows per-user Ollama executable for the default address. Stop requires an owned process handle. Active transport leases, indexing and comparison checks protect work. No process-name termination, automatic startup, idle termination or downloads. Crash and shutdown races under heavy concurrent use remain unqualified.
* Android uses platform PdfRenderer and a private SQLite FTS4 library. Import is content-addressed and database publication transactional. It supports page navigation, keyword results, pinch or double-tap zoom, panning, selected-passage questions and saved answers with a source button. Some renderers provide text without rectangles. Opening a match then looks up the longest matching query term on the original page. This can highlight several occurrences. The Android page geometry is private to that renderer. No SQLite interchange.
* The developer listener is separate from the research API and the UI. It serves only document metadata and bounded lexical evidence. It does not load models. UI and desktop ports are not developer endpoints.

## Local installation and checks

From the repository root follow the [README](../../README.md) for source operation. Windows portable build requires Windows x64 with .NET Framework 4.8 and the installed WebView2 Runtime. Build tools are required only on the build machine.

```powershell
# Use the activated project Python environment
npm.cmd --prefix frontend ci --ignore-scripts
npm.cmd --prefix frontend run build
./desktop/build.ps1 -Smoke
./desktop/build.ps1
```

Use PowerShell 7. The smoke build uses disposable state, checks that the native window renders provider settings and captures a PNG. Only the ordinary build produces a ZIP. Verify its SHA-256 before extracting into a new folder. Run RAG-PDF.exe with the complete folder intact. The EXE is unsigned. Do not bypass system warnings on an untrusted binary. Close the application before upgrading. Uninstall by removing the extracted application folder. Keep %LOCALAPPDATA%\RAG-PDF for the library and preferences. The browser checkout has separate storage.

For Android use JDK 17, Gradle 9.9.4, Android SDK platform 37.2 and Android build tools 36.0.0. The debug build uses app.ragpdf.debug, versionCode 1. The release namespace is app.ragpdf. Android 15 or newer is required. No release signing material was used.

```sh
gradle -p android :app:lintDebug :app:assembleDebug :app:assembleDebugAndroidTest
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
# Run only on a disposable emulator. The test inserts synthetic documents.
adb install -r android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell am instrument -w app.ragpdf.debug.test/app.ragpdf.CheckReader
```

Require the explicit PASS report. Launch RAG-PDF, choose Import PDF, open the file, then Find. Ask prompts for OpenAI configuration and requires selecting the passage to send. The phone works independently. Debug signing is local and unsuitable for distribution. An update requires the same signer and an increasing build code. Do not uninstall to resolve a signature mismatch unless loss of the private library is acceptable.

## Developer access

Initialize the local browser library first. Use the same state and library environment variables for all commands. Issue only the scopes you need. The command prints the secret once to your private terminal. Do not redirect it to logs or pass it in a URL.

```sh
python -m backend.product.developer issue documents evidence
python -m backend.product.developer serve
# In another terminal
python examples/evidence.py
python -m backend.product.developer revoke TOKEN_ID
```

TOKEN_ID is the portion before the dot. Only a random identifier, SHA-256 digest and scopes persist. Revocation applies to subsequent requests. The [OpenAPI contract](developer-api.yaml) documents Bearer authentication and X-RAG-PDF on POST. Bind is 127.0.0.1:5198, no browser origins, four concurrent requests and 60 requests per minute across the listener. Scopes cover the whole library. Local processes running as the same user are trusted by the ordinary UI. Never forward or expose any of these ports. Restoring an old database can reinstate old token hashes. Revoke restored token IDs before serving it.

## Inference compatibility

| Provider | Model listing and text inference | Evidence |
|---|---|---|
| [Ollama](https://docs.ollama.com/api/tags) | Local metadata and chat, local embedding and vision paths | Existing deterministic suite. Installed 0.40.19 managed start, version and stop smoke |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat) | Bearer, models and streaming chat completions | Mock contract. Android uses non-streaming chat with manual model ID |
| [Anthropic](https://platform.claude.com/docs/en/api/models/list) | x-api-key, version header, cursor pagination, Messages events | Mock contract |
| [Gemini](https://ai.google.dev/gemini-api/docs/openai) | OpenAI compatibility endpoint | Mock contract |
| [Groq](https://console.groq.com/docs/openai) | OpenAI compatibility endpoint | Mock contract and browser settings round trip |
| [xAI](https://docs.x.ai/) | Chat completions adapter | Mock only. Current live endpoint behavior unconfirmed |
| [OpenRouter](https://openrouter.ai/docs/api/reference/overview) | Models and chat completions | Mock only. Routing is subject to provider policies |

No real-provider requests or credit consumption. The configured model must accept the request options. Structured tasks prompt for JSON and use existing parsers. Schema enforcement, provider quotas and model access have not been validated live. Token counts are shown in the answer origin when both values arrive. No cost estimates. The Context7 connector rejected authentication, so verification relied on direct documentation, existing implementations and tests.

## Security, recovery and remaining gates

* Cloud text requests may include questions, previous turns, document titles, passages, selected material, notes and generated observations. Study, overview and comparison can make multiple billable requests. The personal memory block and image payloads are excluded from cloud text generation. Prior chat turns can still contain private information. Local vision remains separate. Model output is untrusted and cannot select request destinations or execute tools. Review citations manually. Coverage and resistance to injected instructions are incomplete.
* Back up the stopped engine's library and state together as described in [local storage](local-storage.md). For Windows portable, copy Library and State from the application data directory. Exclude generation.dpapi and generation.pending from portable copies. Keep a separate pre-upgrade snapshot. Restore into empty directories with the engine stopped, verify document IDs, sources and notes, then re-enter credentials. Do not mix Android, browser or desktop databases. No automatic cross-device migration, sync or update.
* Android imports are limited to 64 MiB and 500 pages. PDF parsing is in-process. Malicious PDF isolation, low-memory handling, long-running imports, rotation during work, crash cleanup, accessibility, backup, deletion and battery testing need work. Native UI is experimental. No physical device test, release build, share integration, OCR, mobile embeddings, offline generation or mobile vision.
* Missing or unqualified on desktop and web include custom endpoints, cloud embeddings and vision, compact encoder evaluation, new vector identity migration, persistent credentials outside Windows, full developer write/generation API, standalone browser operation, and installed upgrade qualification. No hosted deployment or live Vercel verification. Existing paired browser behavior has deterministic coverage only.
* Review [PyMuPDF distribution terms](https://pymupdf.readthedocs.io/en/latest/about.html) before any distribution. The repository MIT license does not settle third-party licensing. No commercial permission assumed. Build dependency provenance, signing and full audit remain release gates.


## Qualification evidence

All artifacts and screenshots from this run are in the ignored local directory `.local-temp/v1-evidence/`. They are not part of Git history.

| Area | Classification | Evidence or next gate |
|---|---|---|
| Local browser, reader, notebook, study, comparison, citation panel | Implemented and verified in the deterministic suite | 37 Edge journeys including clipboard reference, keyboard citation navigation, provider settings, outline jumps, figure selection and zoom. Reduced-motion scroll branches added. Screen reader review outstanding |
| Keyword indexing, retrieval without Ollama and retained vectors | Implemented and verified on synthetic PDFs | Page and rectangles checked with unavailable Ollama, mock generation and real PDF worker. No production quality estimate |
| Existing local embedding and visual retrieval paths | Implemented but partially verified | Existing synthetic regressions. No new embedding family or real visual QA benchmark |
| Cloud generation, discovery and credentials | Implemented but partially verified | Six mocked contracts, interrupted stream, cancellation, missing local service, redirects, rate limits and storage reload. No live accounts |
| Managed Ollama | Implemented but partially verified | Windows installed process start/version/stop. Ownership and deferred close tests. No concurrent load or crash qualification |
| Developer listener | Implemented and verified for two read scopes | ASGI authorization, isolation, revocation, evidence geometry and limit checks. Remote service and write scopes not implemented |
| Windows portable app | Experimental | Built, extracted, checked loopback denial, imported and searched synthetic PDF in bundled interpreter, graceful pipe shutdown. Separate native smoke executable compiled from the same host rendered Settings. Normal EXE launch automation was blocked by local command policy. No clean machine install, signed installer or upgrade test |
| Standalone Android | Experimental | Debug APK installed on disposable API 37 ATD. System picker, keyword search, process restart, reading position and retained PDF after debug reinstall. Instrumentation passed synthetic import, duplicate check, FTS, page two highlight pixels, zoom reset and encrypted preference check. No live provider verification |
| Hosted browser | Implemented but partially verified | Paired boundary regression tests only. No deployment |
| Live paid qualification and release signing | Blocked | No authorized credit use or release signing keys |
| Other omitted capabilities listed above | Not implemented | Keep out of release claims |

**Reproduction.** Run `python -m pytest -q tests/product` with the development requirements and existing NASA fixtures, `python scripts/check_ruff_baseline.py`, then `npm.cmd run build`, `npm.cmd test -- --reporter=dot` and `npm.cmd run test:e2e` in frontend. Windows used Python 3.10.11, Node 24.14.0 and Edge. Use distinct pytest basetemp paths for simultaneous runs.

* Before changes, 427 product tests passed and the POSIX-only test skipped. 66 UI tests passed and production build succeeded. After changes, 445 passed, one POSIX skip and a Starlette TestClient deprecation warning. UI 66 passed, build successful, 37 browser journeys passed. Ruff comparison unchanged at 164 recorded findings. Runtime pip-audit and npm audit --omit=dev reported no known vulnerabilities. These exclude historical research and do not establish overall security.
* Intermediate failures included a shared pytest scratch path, an Ollama transport call that broke a keyword-only test double, a checkbox reverting before the async save, and an outline indicator preceding page movement. Isolated temporary directories, restored call semantics, immediate feedback with rollback and coordinated scroll targeting fixed them. Android returned empty text bounds on the emulator. The fallback now checks actual rendered match pixels in instrumentation. Android lintDebug reports no issues. Gradle reports deprecations ahead of Gradle 10.
* Before screenshots include before-settings1366.png and before-library390.png. After screenshots include cloud-settings1366.png, cloud-settings390.png, windows-current.png and android-match.png. Android capture is the Activity decor drawn during instrumentation, not an OS screenshot. Browser logs record the interaction runs.

**Performance probe.** Run `python scripts/product_probe.py` in the development environment with psutil installed. For comparison export backend/product and tests/support from 4ebacc1 to a temporary directory using git archive. Invoke the same script by absolute path from that directory, then from this checkout. Three alternating pairs on this Windows machine, fresh storage each time, concurrent test load and uncontrolled filesystem caches. Medians below. A deterministic fake supplies embeddings. This is a smoke measurement, not a speedup claim.

| Metric | 4ebacc1 | Working tree |
|---|---:|---:|
| Process spawn to first healthy HTTP response | 2.617 s | 2.058 s |
| Engine interpreter RSS at health, excluding venv shim | 55,627,776 B | 55,754,752 B |
| Ten synthetic pages to ready, 50 ms polling | 753 ms | 715 ms |
| First search for quartz | 13.18 ms | 10.35 ms |
| Top result | Page 7 in 3/3 | Page 7 in 3/3 |
| Library, state and temp combined | 618,331 B | 618,331 B |

An isolated first baseline run before implementation took 1.047 s to health and 328 ms to ready, illustrating load variance. The extracted Windows engine reached health in 1.147 s in a separate run. Android emulator cold Activity launch reported 229 ms after reinstall. No controlled warm/cold breakdown, peak RAM, GPU, real generation latency, multilingual retrieval, model cost, physical battery or thermal results.

**Local builds.** Verify with `Get-FileHash` in PowerShell. The ZIP contained 1,477 files and 124,201,653 extracted bytes. No PDF, database, credential blob, keystore or model-weight files were found in the extension scan. Android apksigner verified the debug signature.

| File | Bytes | SHA-256 |
|---|---:|---|
| RAG-PDF-Windows-x64.zip | 47,603,258 | 003D916553E45EF70F3990682090F7C8BE3AF8180AF91A07752D058556FAB28D |
| RAG-PDF-debug.apk | 2,520,195 | 782F8DC69F8F2180CEB5B5D341C7A0AC84B3EF9D1A733D526BF6A535141A1FC7 |

Resume with an independent security and product review, clean Windows install/upgrade exercise, Android document isolation and recovery work, then opt-in real-provider and corpus qualification. Keep release publication disabled.
