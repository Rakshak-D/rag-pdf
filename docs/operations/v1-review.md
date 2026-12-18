# RAG-PDF V1 engineering review

Windows checkout, 18 December 2026. **Release on hold.** This supersedes the [first qualification checkpoint](qualification.md). No release, deployment, signing purchase or repository push. The review used the working tree, Git diff, existing tests, official documentation, local builds, live synthetic tests and emulator observations. It was a second pass by the implementing agent. Independent human review and comprehensive accessibility and device testing remain outstanding.

## Install and recover

The local test builds, SHA256SUMS.txt, screenshots, recording and logs are in `.local-temp/v1-review`. Keep this ignored directory outside source history. Compare `Get-FileHash -Algorithm SHA256 <file>` with the entries below before use.

* **Windows x64** requires .NET Framework 4.8 and WebView2 Runtime. Extract the entire ZIP into a new folder and launch RAG-PDF.exe. Keep the runtime, frontend, backend and DLLs together. No development tools or model weights are required at launch. This unsigned build can trigger Windows warnings. Respect operating system blocks. For upgrade, exit the old host, back up the application data, extract alongside the old version and test the copy before removing the old program folder. No installer, automatic update, uninstaller or verified clean-machine launch. To remove the portable program, exit it and remove only that extracted program folder.
* **Android 15+** requires ARM64 or x86-64. On a test phone, verify the APK and install with the system package installer or `adb install -r RAG-PDF-debug.apk` on the intended device. The debug package is `app.ragpdf.debug`, versionCode 2. Updating requires the same signer. Never uninstall to work around a signing error if you need the private library. Uninstall removes that library. Do not entrust the debug build with sensitive data. The APK contains CPU runtime libraries for both architectures and no MiniLM weights.
* **Local web** follows the [source instructions](../../README.md). In the application environment install `python -m pip install -r requirements-compact.txt` for optional ONNX support. The Windows portable runtime includes CPU inference. Choose Settings → Models → Answer provider, enter a key, list models or enter an ID and save. In Search choose a local CPU download and then Use model, enable keyword search, or explicitly authorize cloud indexing. Configure cloud vision separately. The hosted paired launcher remains local-only and does not expose cloud credential, developer or engine management controls.
* **Android setup** uses Models for independent answers, cloud embeddings and images. Import a PDF through the document picker or share it from another app. Find works immediately on extracted text. Index applies only to the open book. MiniLM downloads on confirmation. Cloud indexing shows the passage and batch counts. Ask → A passage lets you select exactly what to send. To ask about an image, zoom and pan, choose Ask → Visible page area, inspect the preview and confirm. An image request can include the entire page when zoomed out.
* **Backup** with all processes stopped. Copy desktop `%LOCALAPPDATA%\RAG-PDF\Library` and `State` together. The source launcher defaults to `data/library` and `.local-state/app`. Preserve SQLite side files. Exclude *.dpapi and *.pending from portable backups. Restore matched directories with the corresponding application build into an empty location, retain the originals and re-enter keys if needed. Token hashes can become active again after a restore. Revoke them before enabling developer access. There is no supported cross-platform archive import or Android export. Never substitute an Android SQLite file for the desktop database.
* **Recovery** keeps existing vector archives and the previous active space during rebuild. Paused cloud requests require explicit confirmation after failure. Check quota, credentials, model and connectivity first, then confirm the embedding settings and retry failed imports. If a provider changes the calibration vector, choose a distinct stable model ID. Do not delete probe records to force incompatible spaces together. Android uses an additive schema and atomic replacement per book. After interruption the prior index remains available. Repeat a cancelled or interrupted build manually. A crash during import can leave an unreferenced file. Re-import the original PDF.

## Provider and embedding matrix

| Provider | Desktop and local browser | Verification and limits |
|---|---|---|
| [Ollama](https://docs.ollama.com/api/ps) | Installed models, streamed answers, embeddings, optional qualified picture space, local vision | Existing regression fixtures and earlier Windows start/stop exercise. Full real model suite and crash races remain open. |
| [Groq](https://console.groq.com/docs/api-reference) | Bearer, OpenAI-compatible streaming, extended usage fields, model context where listed | Live text with keyword search and MiniLM. Phone adapter unverified online. No Groq embedding route. |
| [Google Gemini](https://ai.google.dev/gemini-api/docs/openai) | Native [catalog](https://ai.google.dev/api/models) with method and token-limit filtering. Compatible generation, selected images and embeddings. | Live text, selected chart, embeddings and cancellation. The compatibility endpoint can omit the first zero index. Phone adapter unverified online. |
| [OpenAI](https://platform.openai.com/docs/api-reference/chat/create) | Bearer, streaming usage option, image content parts, [embeddings](https://developers.openai.com/api/reference/resources/embeddings/methods/create) | Mocked contracts, no account or model access verification. Phone adapter unverified online. |
| [Anthropic](https://platform.claude.com/docs/en/api/messages-streaming) | Messages API, version and key headers, paginated discovery, separate system field, native SSE and image blocks | Mocked text and pagination. Image acceptance unverified. |
| [OpenRouter](https://openrouter.ai/docs/api/reference/streaming) | Compatible stream, listed context length and image input modalities where available | Mocked text. Upstream routing and privacy depend on the account. |
| [xAI Grok](https://docs.x.ai/developers/rest-api-reference/inference/models) | Separate compatible adapter for api.x.ai | Experimental. Current docs also show api.grok.com. Legacy endpoint and model access need live confirmation. Saved keys are never migrated to another origin. |
| Custom compatible | Set `RAG_PDF_COMPATIBLE_URL=http://127.0.0.1:8000/v1` before starting the engine, using an operator-approved port. Requires a key. | Experimental. Literal loopback, restricted ports, no DNS or redirects. No arbitrary remote endpoints. URL validation tested. Trust the process listening on the selected port. |

Discovery does not prove model entitlement, vision support or pricing. Metadata is cached for 120 seconds on the engine. Manual entry and refresh remain available. Android lists compatible endpoint IDs and has manual entry, with less metadata and no equivalent pagination. Desktop structured requests use a schema in the prompt and application validation. Provider-native strict JSON enforcement is incomplete. Do not assume every listed model supports every parameter. Quotas vary by model and organization. There is no automatic model fallback, paid validation, pricing estimate or billing-tier lookup.

| Passage engine | Identity and activation | Evidence |
|---|---|---|
| Ollama and optional research worker | Existing digest, recipe and dimension guards and staged activation | Existing regression suite. Research packages excluded from portable runtime. |
| MiniLM L6 v2 | Pinned quantized weights and vocabulary, NFD WordPiece, 256 tokens, mean pooling, normalized 384 dimensions | Engine and emulator inference. Preferred for constrained devices. |
| BGE Small EN v1.5 | Pinned quantized weights and vocabulary, 512 tokens, CLS pooling and retrieval query instruction | Desktop CPU benchmark only. |
| OpenAI or Gemini | Separate credential, provider, ID, recipe and dimension. A synthetic calibration input in each batch checks for drift before comparing vectors. | Real Gemini and mocked error, order, drift and consent checks. A probe cannot certify every possible provider revision. |
| Keywords | FTS5 on desktop, FTS4 on Android | No inference dependency. The phone uses rank fusion over keyword candidates and dense scores. |

Changing answer providers leaves embedding identity and the indexed timestamp unchanged in tests. Compact models are opt-in. The benchmark is too small to justify silently downloading one or setting an unconditional multilingual default. Long inputs can be truncated. There is no learned reranker added in this pass. Desktop text search can still use captions. The image embedding path retains independent shared-space qualification. Image reasoning only applies to the region actually sent.

## Live evidence

Only the two approved free organizations were used. The operator confirmed billing disabled for Google and the Free plan for Groq. Eligibility was checked against [Google pricing](https://ai.google.dev/gemini-api/docs/pricing) and [Groq free limits](https://console.groq.com/docs/rate-limits). No billing changes or paid account requests. No billing ledger access. Model IDs below record observations and are not defaults.

* Groq listed 11 models. The permitted selection was openai/gpt-oss-20b. **3 inference requests** included keyword QA, a stream closed after first text at 266 ms, and local MiniLM QA. The two answers returned 14:35 with a cited page 2 and geometry in 469 and 594 ms. Provider counts were 263/68 and 282/115 input/output tokens. MiniLM ranked page 2 first for both the synonym and mixed query.
* Gemini listed 55 generation entries and six embedding entries after method filtering. Selected gemini-3.1-flash-lite and gemini-embedding-001. **4 inference and 9 embedding requests**, including an initial indexing failure and a separate response-shape check. The first row omitted index zero. A regression test covers that observed encoding. The rerun ranked page 2 first for “doctor” without a lexical match in 625 ms and “emergency doctor” with both signals in 547 ms. Grounded QA returned 14:35 with cited geometry on page 2 in 15,938 ms, 222/14 tokens. The selected PDF bar chart returned 2022 with a viewed, cited page 1 source in 1,859 ms, 1,357/19 tokens. First text in the cancellation check took 1,141 ms.
* The live harness used a disposable library and an unavailable Ollama address. Requests used Windows user environment credentials in memory. No user PDF was sent. Cancellation verified local stream closure, with no proof of provider-side billing termination. Rate limits and credential failures were exercised with mocks. Neither provider was driven into quota exhaustion. All other providers and Android calls remained offline. Future runs require fresh authorization, current pricing and explicit model allowlists. See `python -m scripts.provider_smoke --help`. Per-invocation guards do not track the total across invocations.

## Developer integration and safety

The original read-only listener is documented in [the checkpoint](qualification.md#developer-access). For the integrated API, set `$env:RAG_PDF_DEVELOPER_API = '1'` in PowerShell before running the local source launcher. Keep the research workbench disabled. This option reuses the running UI engine on port 5173. The desktop host still requires its private IPC header. Do not run competing engines on a shared state directory.

After initialization use `python -m backend.product.developer issue documents generate` in a private terminal. Run `python examples/answer.py` and enter the token at the hidden prompt. Revoke it with `python -m backend.product.developer revoke TOKEN_ID` using the portion before the dot. [OpenAPI](developer-api.yaml) lists the versioned endpoints. Each scope spans the whole library. Grant delete only for deliberate irreversible removal. Ingest, jobs, hybrid and generate can cause provider charges. Tokens do not grant settings or key access. The limiter counts up to four concurrent requests including streams and 60 attempts per minute. Revocation affects subsequent requests. An abrupt process exit can leave a temporary developer conversation.

Windows DPAPI protects each inference slot separately. Other desktop platforms keep session keys. Android uses Keystore AES-GCM with provider binding and supports legacy OpenAI ciphertext. Model requests reject redirects. The operator controls the local compatible endpoint. Typeahead in the command palette uses no cloud embedding calls. Explicit searches, questions and indexing may transmit content. The full indexed text can leave the machine during cloud indexing. Local files and databases remain readable to the OS account. Treat browser extensions, other local processes and the host OS as trusted. A bearer token protects the developer routes, not the existing same-user local UI. Never expose the listener or use a public proxy.

The Android parser runs in a non-exported isolated service with a read-only file descriptor and output pipe. It bounds file size, pages, text blocks, geometry and bitmap dimensions. The activity keeps SQLite and network access. The parser can still consume resources until timeout. Android content providers, long-running operations, lifecycle transitions, malicious documents and large scanned files need more stress testing. Neither app executes instructions found in PDFs. Evidence resolution uses application-supplied identifiers and coordinates. A valid citation does not certify the truth of every generated claim.


## Platform coverage

| Capability | Windows and local browser | Paired web | Standalone Android |
|---|---|---|---|
| PDF ownership and reading | Local library, PDF.js, source-linked highlights, return to the pre-citation scroll position, remembered zoom, heading filter for long outlines | Paired engine owns the library | App-private PDFs, page restore, zoom, panning, source highlights |
| Retrieval | Keywords, compatible dense vectors and fusion, captions and qualified picture retrieval | Existing local engine, restricted provider controls | Keywords, MiniLM, opt-in cloud vectors, per-book hybrid search. No automatic figure index |
| Answers | Streaming, citations, protected keys, independent selected-region vision | Local runtime through pairing | One selected passage or previewed page crop, nonstreaming, source-linked answer history |
| Research tools | Notebook, Study, Compare, conversations and memory retained | Existing tools | No Notebook, Study, Compare, memory or multi-turn context |
| Background work | Existing staged indexing, cancellation and retries with explicit cloud pause | Engine lifecycle | Serialized worker, transactional rollback, manual re-index after interruption. No durable background scheduler |
| Distribution | Experimental unsigned Windows portable build, local web tested | Regression coverage only, no deployment | Debug APK verified in emulator. No physical device test |

The browser journey follows a figure, returns within two CSS pixels of the prior position and verifies keyboard focus. The first review found an overlay obscuring text. The final control sits in the reader toolbar. The redundant delayed second scroll was removed. Long jumps avoid rendering intermediate pages. Motion follows reduced-motion preferences. Reader zoom is a local preference. The first-run banner now distinguishes an offline Ollama model from an available independent search model.

## Reproducible measurements

Times reflect this Windows machine under changing concurrent load. They are observations, not speedup claims. Use the application test environment with psutil. Run the following from the repository root.

```powershell
python -m scripts.product_probe
python -m scripts.compact_benchmark .local-temp/encoders onnx:all-MiniLM-L6-v2
python -m scripts.compact_benchmark .local-temp/encoders onnx:bge-small-en-v1.5
./desktop/build.ps1 -Smoke
./desktop/build.ps1
python -m scripts.desktop_probe ".local-temp/extracted-folder"
python -m scripts.desktop_probe ".local-temp/extracted-folder" --encoders .local-temp/encoders
```

Replace the encoder directory with the engine State/encoders folder after explicit installation. Run the product probe three times. The web series used the same ten-page fixture and polling interval with fixed disposable ports and browser captures added after timing.

| Web engine metric | Original baseline median | Current median |
|---|---:|---:|
| Launch to health | 2.617 s | 2.047 s |
| Interpreter RSS at health | 55,627,776 B | 55,799,808 B |
| Ten pages to ready | 753 ms | 437 ms |
| First search | 13.18 ms | 16 ms |
| Right page first | 3/3 | 3/3 |
| Library, state and temporary files | 618,331 B | 618,331 B |

A separate headless Edge run at 1366 × 840 took 1,333 ms from library click to the first attached PDF text span. On that document, 120 animation frames scrolling 14 CSS pixels each had a median interval of 6.9 ms, p95 7.3 ms and maximum 7.8 ms. This measures browser scheduling, not physical display output.

| CPU encoder | Paraphrase top 1 | Exact top 1 | Multilingual top 1 | Query median | Load and embed 12 | RSS change |
|---|---:|---:|---:|---:|---:|---:|
| MiniLM | 11/12 | 12/12 | 1/3 | 2.49 ms | 385 ms | 81,108,992 B |
| BGE Small | 12/12 | 12/12 | 1/3 | 3.33 ms | 284 ms | 107,573,248 B |

The extracted Windows runtime took 1,805 ms to start and 1,388 ms to restart with MiniLM selected. Ready RSS was 61,919,232 B. Indexing ten pages took 1,363 ms. A paraphrase took 7.15 ms, then 199.92 ms after a restart that loaded the encoder lazily. The next exact search took 4.59 ms. Engine peak working set during import was 330,600,448 B. Keyword-only startup took 1,434 ms and indexing took 1,074 ms. Peak working set was 330,797,056 B. The keyword query took 2.86 ms. Both runs found page 7 again after restart. These exclude WebView and child process memory.

The Android 17 API 37 x86-64 emulator installed the new debug build with adb install -r and preserved earlier synthetic files. Cold launch took 431 ms and hot resume 64 ms. Library process PSS was 39,867 KiB. A fresh two-page PDF took 576 ms to import, MiniLM load and build took 485 ms and a cancellation plus semantic lookup took 8 ms. Weights were copied into the disposable app sandbox for testing. The device download path, live API path, battery, thermal behavior, ARM hardware, low-storage handling and full upgrade matrix remain unverified. Use the [instrumentation commands](qualification.md) after installing MiniLM. Require a MiniLM timing in the output for the vector check.

## Licensing and distribution

The root MIT license covers project code. [PyMuPDF and MuPDF](https://pymupdf.readthedocs.io/en/latest/about.html) offer AGPL and commercial terms. Before distributing a combined Windows build, resolve applicable obligations including corresponding source and notices or obtain suitable commercial rights. No commercial grant has been assumed. Python carries its own license, WebView2 has Microsoft terms and the build includes frontend notices and installed wheel metadata. [ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) is MIT licensed. Android includes the runtime license and third-party notices. The Windows wheel includes three tiny sample ONNX files totaling 903 B. Neither distribution includes user PDFs, private databases, secret blobs or pretrained passage weights.

The [MiniLM conversion](https://huggingface.co/Xenova/all-MiniLM-L6-v2) lists Apache 2.0 and the [BGE source](https://huggingface.co/BAAI/bge-small-en-v1.5) lists MIT. Weights are opt-in downloads pinned by digest. Confirm all conversion, tokenizer and third-party redistribution rights before bundling. Dependency scans found no known issues in the explicitly audited Python runtime pins or npm production dependencies. This excludes unpinned optional transitive tooling, the historical research environment, full native SBOM and exhaustive OS security review. The Android lint warning concerns a newer available ONNX runtime.

| Local artifact | Bytes | SHA-256 |
|---|---:|---|
| RAG-PDF-Windows-x64.zip | 61,570,019 | 6B9DAA159936B4C995313FE4AAC4884AB4C25131AA92F5B3F574F6CE1AF4AC80 |
| RAG-PDF-debug.apk | 45,542,172 | 20B7C9BFFB876D72EA365B23D7250087C0F80F01A77DCC9B1635BC5DDD7474EC |

The ZIP contains 1,813 entries totaling 163,495,656 uncompressed bytes. The APK passed apksigner v2 verification, zipalign and ELF 16 KiB alignment checks on both ABIs. A local scan of the diff and decompressed artifacts found neither authorized provider key. This exact-value check is only one defense.

**Release blockers** include the automatic review rejection of the normal Windows executable launch (blocked by policy), lack of a clean Windows VM, absence of a signed installer and uninstall test, unresolved distribution licensing, no Android release signer or physical device, incomplete mobile recovery and provider verification, and the absence of an external security and accessibility assessment. The smoke build uses an isolated profile and automatically exits after capturing Settings. It does not establish ordinary executable launch. There was no attempt to bypass the rejection.

## Final qualification

* **Implemented and verified within the stated tests.** Windows product pytest had 452 passes, one POSIX-only skip and one Starlette test-client deprecation warning in 378.49 s. React tests passed 66/66. The production frontend built successfully and Edge Playwright passed 38/38 in 3.2 minutes using deterministic inference. This includes highlighting, selections, comparisons, study, evidence collections, citation return, phone layout and provider settings. API tests exercised independent scopes, revocation, ingestion, hybrid evidence, geometry, streamed answer cleanup, model listing and deletion. The CI Ruff baseline remained at 164 findings with zero new baseline violations. A separate direct Ruff inspection also flags import ordering, nested contexts and broad error containment in changed files. The baseline does not cover all of these. Targeted syntax and name checks passed.
* **Implemented but partially verified.** Real Groq and Google transport subsets are recorded above. Other adapters have deterministic coverage only. No live 429 was induced. Managed Ollama is Windows-only, protects owned processes and rejects busy stops. Automatic idle shutdown, resource diagnostics and an exhaustive concurrent shutdown matrix are absent. Hosted pairing has local regression coverage, with no new Vercel production verification. Existing OCR, difficult layouts, multilingual search and grounded multi-document quality require a larger evaluation.
* **Experimental.** Windows WebView2 smoke, extracted engine probes, integrated developer operations and standalone Android. Gradle debug assemble and lint passed with one dependency-version warning. CheckReader printed PASS for import, deduplication, FTS, source pixels, zoom, protected-key round-trip and corrupt PDF rejection. It additionally checked the zoom crop, MiniLM synonym ranking, cancellation and hybrid ordering. The image-sharing preview and live provider experience have no physical-device qualification. No Android release build was signed.
* **Blocked.** Normal Windows executable verification, clean-machine install and physical-device testing as described above. Automatic review rejected the ordinary executable start. No live requests were authorized for the remaining cloud accounts.
* **Not implemented.** Signed installer, automatic updates, standalone browser storage, mobile offline generation, mobile Notebook/Study/Compare, automatic mobile figure detection, mobile streaming, resumable mobile background work, library interchange and sync. No MCP bridge or public relay was added.

Repeat regression tests with `python -m pytest -q tests/product`, then in frontend run `npm.cmd run build`, `npm.cmd test -- --reporter=dot` and `npm.cmd run test:e2e`. To record the focused interaction set `RAG_PDF_RECORD=1` for the browser command with `-- --grep "exact return point"`. The local evidence directory includes return.webm, reader-return.png, android-match.png, windows.png, search.png, phone and wide screenshots, logs and checksums. The prior baseline remains in `.local-temp/v1-evidence`. Do not publish these local folders.
