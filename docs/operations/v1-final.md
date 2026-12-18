# RAG-PDF V1 qualification

18 December 2026 · Reviewed from 47abb91. **Public release remains on hold.** This is a local engineering qualification by the implementing agent. A separate human audit, legal clearance and device acceptance are outstanding. The [earlier review](v1-review.md) retains the authorized live results, migration context, API scopes and detailed recovery instructions. No provider requests were made in this pass. No publication, license change, billing change or remote deployment.

## Local artifacts

Files are under `.local-temp/v1-final` in this checkout and excluded from Git. Check `Get-FileHash -Algorithm SHA256 <path>` before installation. Compare against a trusted copy of these hashes. Local checksums alone do not establish publisher identity.

| File | Bytes | SHA-256 |
|---|---:|---|
| RAG-PDF-Windows-x64.zip | 61,201,116 | a7d4a056be14e646249c09cefde5da9a3ec589f3abae8b125f4c7beb447a1460 |
| RAG-PDF-arm64-debug.apk | 22,223,565 | c760d060f602906162021b4d4afaf4eface43e37f271a4345fb2a781457000e2 |
| RAG-PDF-x86_64-debug.apk | 26,047,495 | f54cdb5b82ae2286764ed86d9582083dc7f43169223e209acaaaae25affc04e9 |

Both APKs pass apksigner v2 verification and zipalign with 16 KiB page alignment. The debug signer SHA-256 fingerprint is `945a34c5fdef798eee9719265f2e16838c3faeefd0ddb69abbd9fb3c1633df36`. The bytecode in all four DEX entries matches across builds. Native code differs. The verifier checks CRCs, safe member names, unwanted files, packaged notice hashes, ABI membership and ELF LOAD alignment. The APKs contain 19,448,264 and 23,272,344 bytes of native runtime libraries respectively. Selecting the intended ABI reduced the earlier 45.54 MB universal package to 22.22 MB for ARM64. No model weights or evaluation PDFs are packaged.

## Acceptance matrix

Verified means the stated test ran. Partial covers untested hardware, services or failure modes. Experimental paths need further qualification.

| Area | Windows and local browser | Android | Hosted web |
|---|---|---|---|
| Library, reading, local storage | Verified in browser, isolated WinForms and embedded runtime. Ordinary EXE blocked | Standalone, private copies, FTS4, SQLite and isolated PdfRenderer verified on emulator | Paired local engine, no deployment test |
| Evidence | Verified keyboard preview, Escape, source jump, panel sizing, copy, saved regions, return position and figure workflows | Page geometry, tap zoom, history links and selected-area workflow. Partial. No desktop figure catalog | Shared reader, pairing regression coverage |
| Notebook, Study, Compare | Existing browser journeys passed | Verified manual excerpt saving with optional question, reveal, two-excerpt comparison and source return. No scheduler or generated matrix | Shared frontend |
| Retrieval | FTS5, MiniLM, BGE, hybrid and replacement guards verified offline. Ollama and optional visual path partially verified | FTS4, MiniLM, rank fusion and interrupted replacement verified on emulator. No BGE | Existing engine's indexes |
| Generation and vision | Prior live Groq and Gemini results only. Other accounts untested | Non-streaming compatible text and selected PNG. Mock transport only. No local generation | Existing paired operations. No new credential management |
| Engine, API and credentials | Local controls, DPAPI, scoped opt-in [API](developer-api.yaml) and pairing partially verified. No remote service | Keystore and separate provider slots. No server or companion dependency | No standalone browser storage or public key relay |
| Distribution | Experimental unsigned portable ZIP. No trusted installer | Debug evaluation APK. Physical verification blocked | No publishing action |

### Providers and index identity

| Adapter | Supported path | Qualification |
|---|---|---|
| [Gemini](https://ai.google.dev/gemini-api/docs/openai) | Native engine catalog with method filtering, compatible generation, image and embedding calls | Prior live 4 inference and 9 embedding calls including failed indexing. Grounded text, figure, cancellation and semantic queries. Android transport mocked |
| [Groq](https://console.groq.com/docs/api-reference) | Compatible generation and extended usage, separate from xAI | Prior 3 live text calls and model listing. Vision mocked, no embedding route |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | Streaming chat, images and embeddings | Mock contracts. Model-specific input restrictions and real accounts unverified |
| [Claude](https://platform.claude.com/docs/en/api/messages-streaming) | Messages SSE, system field, key and version headers, image blocks | Mock contracts and pagination only |
| [OpenRouter](https://openrouter.ai/docs/api/reference/streaming) | Chat, selected images and listed context metadata | Mock contracts, including partial interruption. Upstream data policy depends on routing |
| [xAI](https://docs.x.ai/developers/rest-api-reference/inference/chat-completions) | Separate compatible adapter | Experimental. api.x.ai remains pinned. Current documentation also describes api.grok.com. No credential migration |
| Custom | Operator-configured literal loopback URL with restricted port and path | Experimental. Validation tested. No arbitrary remote host or redirects |
| [Ollama](https://docs.ollama.com/api/ps) | Optional local generation, embeddings and independently qualified vision | Simulated in browser tests, earlier lifecycle checks. No new full real-model run |

Android offers OpenAI, Groq and Gemini for answers, Gemini and OpenAI for embeddings, the three answer providers for images, and manual IDs. Its compatible model list has less metadata than desktop. Neither discovery nor a mock proves entitlement, pricing or model capability. Provider errors can preserve partial text. No retry to a different billable model. Real requests require fresh permission. Prior cancellation probes observed first text after 266 ms for Groq and 1,141 ms for Gemini. Prior synthetic Groq answers took 469 and 594 ms. Gemini text took 15,938 ms and chart reasoning 1,859 ms. These are historical observations, not current latency promises.

| Search option | Compatibility and activation |
|---|---|
| Keywords | FTS without a model, still available with Ollama stopped |
| MiniLM L6 v2 | Opt-in pinned quantized model, 256-token WordPiece, normalized mean pooling. Windows and Android tested independently |
| BGE Small EN v1.5 | Opt-in 512-token recipe, query instruction and CLS pooling, desktop only |
| OpenAI and Gemini | Separate credential and model, calibration input and dimension checks. Gemini had earlier live desktop coverage. Mobile replacement and quota failure mocked |
| Ollama and qualified visual indexes | Retain existing model identity, recipe, digest and dimensionality checks. Visualization of a retrieved figure does not assert the image was sent |

The answer model is outside the embedding identity. Existing tests check that switching it preserves the indexed timestamp. Keep indexes platform-specific. Android's new saved table is additive. It stores page, source text, geometry and the optional question, with a uniqueness constraint. It leaves previous documents, answers and vector spaces intact.

## Retrieval

The [offline evaluator](../../scripts/retrieval_qualification.py) imports three NASA PDFs, an [academic paper](https://arxiv.org/pdf/1706.03762) and two controlled fixtures. It searches across six documents, 53 physical pages and 109 passages. It checks for source rectangles and valid page ranges. Scores count questions with the expected document and page at rank one or within five passages. Multiple accepted pages are declared in the fixture. This is an engineering regression set, not a language benchmark.

| Method | Top 1 / 36 | Top 5 / 36 | Exact top 1 / 6 | Paraphrase / 9 | Layout, chart and equation / 9 | Same language / 4 | Cross-language top 1, top 5 / 8 | Median search |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| Keyword | 27 | 29 | 5 | 9 | 8 | 4 | 1, 1 | 0.76–1.08 ms |
| MiniLM hybrid | 25 | 32 | 4 | 9 | 8 | 4 | 0, 4 | 6.57 ms |
| BGE hybrid | 26 | 31 | 5 | 9 | 8 | 4 | 0, 3 | 8.37 ms |

Full indexing took 7.733 s with MiniLM and 19.827 s with BGE. Exact terms and same-language queries dominate here. English-oriented models improved top-five recall and lost first-place hits. No change to defaults or language-independent confidence cutoff. In four absent-answer probes, FTS returned 4, 0, 5 and 5 candidates and both hybrids returned five on every question. A candidate is insufficient to establish support. Live abstention, visual reasoning accuracy and multilingual generalization remain open. The earlier 12-query fixture used different documents and cannot establish a before/after accuracy delta.

## Measurements and regression evidence

Single observations under Windows with concurrent build activity. Treat differences as measurements on this checkout. They do not establish general speedups.

| Gate | Earlier checkpoint | This pass |
|---|---|---|
| Product pytest | 452 passed, 1 skipped | 464 passed, 1 platform skip, one Starlette test-client deprecation warning. All 12 new provider and corruption cases rerun successfully |
| Vitest and Playwright | 66 and 38 passed | 66 and 38 passed. Production build passed. Deterministic fake Ollama for browser interactions |
| Edge reader, 1366 × 840 | 1,333 ms click to first text, 6.9 / 7.3 / 7.8 ms frame interval | 1,398 ms to first attached text, 6.9 / 7.2 / 7.4 ms median, p95 and max over 120 programmatic scroll frames. Frame timing is browser scheduling |
| Extracted Windows MiniLM | 1,805 / 1,388 ms start and restart. 1,363 ms ten-page index | 1,081 / 957 ms, 994 ms ten-page index. 61,980,672 B engine ready RSS, 330,792,960 B engine peak. Synonym 4.81 ms, first after restart 201.14 ms, then exact 4.88 ms. 23,834,286 B state including model |
| Extracted Windows keywords | 1,434 ms start, 1,074 ms index, 2.86 ms query | 1,055 / 1,025 ms, 812 ms index, 2.67 ms initial query. 330,833,920 B peak and 580,968 B state during import |
| Isolated Windows host | Settings capture only | 4.58 s to Settings and 6.41 s cumulative to imported reader text. 990.94 MiB sampled peak and 577.34 MiB median settled sum across observed host, engine and WebView processes. 1.37% of one CPU core in a short settled window. No observed descendants after 3 s |
| API 37 emulator | 431 / 64 ms cold and hot, 39,867 KiB library PSS | 318 / 36 ms, 41,698 KiB during this iteration. Final instrumentation imported two pages in 178 ms, generated and imported 100 simple pages in 89 ms, loaded and indexed with MiniLM in 204 ms, cancelled and searched in 3 ms |
| API 35 emulator | No prior sample | 896 / 191 ms, 34,279 KiB cold library PSS. Rotation run imported two pages in 717 ms, generated and imported 100 in 253 ms, MiniLM load and index 331 ms, cancel and rank 16 ms |

The web synthetic engine reached health in 1.56 s. Ten pages reached ready in 691 ms, page 7 resolved in 16.15 ms and storage was 618,331 B. The Windows ZIP expands to 162,758,619 B. Desktop working-set sums may count shared WebView pages more than once and miss short-lived peaks. A 3.5 s wait captured startup activity. The final observer waits 15 s in the isolated smoke harness only and samples at 100 ms intervals. The first port collision occurred while another test owned 5197. Serial execution succeeded. Neither the full interactive production shell nor sustained battery impact has been measured.

The 1080 × 2340 Android 15 software-rendered emulator reported 17 janky frames of 53 across launches and resumes, median 24 ms and p95 121 ms. This small sample includes window transitions. Smoothness on hardware remains an open gate. API 37 Google ATD repeatedly aborted Android system_server in the graphics mapper while freezing the display for rotation. Changing emulator graphics backends did not resolve the assertion. The same APK and explicit rotation check passed on Android 15 AOSP, including page 2 geometry in landscape. Both emulators passed activity recreation. We used private pre-seeded MiniLM weights, a synthetic share grant to the app, a broken file, duplicate imports, cancellation, mock quota and connection failures. Repeated instrumentation recovered a synthetic Keystore value across processes. Six pre-existing synthetic PDFs survived the upgrade from versionCode 2 on API 37. No destructive downgrade was attempted. Interrupting a live request, provider-side cancellation and arbitrary process death during a database commit remain unqualified.

Evidence in the local folder includes windows.png, windows-reader.png, preview.png, source.png, search.png, android-*.png, preview.webm and android.mp4. The recordings decoded fully, 213 and 326 frames respectively. The Android stills are activity decor captures. Repeated synthetic imports can produce the same text from distinct fixture PDFs. The reader returns from a source to the active comparison or study list. The MP4 is emulator screen recording. The browser recording uses the synthetic Orbit fixture. See retrieval.jsonl for per-question ranks.

## Security assessment

* The privileged desktop origin is fixed to loopback. A per-launch secret travels over the parent pipe and is injected by the host for the local origin. Duplicate IPC headers are rejected. Process startup clears common API-key, secret and token variables from the host environment before children start. This is defense in depth. Same-user malware, browser extensions and access to unlocked sessions remain trust boundaries.
* The [developer API](developer-api.yaml) is opt-in and uses hashed, scoped tokens. A token applies to the whole library within each granted scope. Rate and concurrency limits, origin checks, path containment and scoped operations have regression coverage. Revocation governs future requests. Credentials do not confer remote access. Keep the local UI and developer API off public interfaces. See [usage and revocation](v1-review.md#developer-integration-and-safety).
* Custom generation stays with approved numeric loopback endpoints. No arbitrary DNS or cross-origin redirects. Review the selected listener before trusting it with a key. Cloud generation sends selected evidence and conversational context. Cloud embeddings can send a whole book. Vision may send an entire page if the user confirms that view. Model IDs reflecting a key are filtered. Bounded stream handling rejects lines over 512,000 bytes or decoded streams over 4,000,000 bytes, including unterminated data. Interruptions, provider filters and quota failures were mocked.
* On Android, the app verifies the content URI grant before asking to import, keeps the parser isolated, rejects malformed files, binds decrypted credentials to the expected provider and checks the embedding space before activation. Backups are disabled. Device-private storage does not encrypt a library against a privileged user or debugger. Use synthetic data with debug builds. Indexing is foreground work on a serial executor. Interruption may require re-import or manual reindexing.
* Source text remains untrusted. The model cannot grant permissions, resolve arbitrary files or supply highlight coordinates. Incorrect interpretations and prompt injection remain possible. Vector corruption checks now discard invalid non-unit and nonfinite entries while keeping lexical retrieval. No new archive importer, cross-device synchronization, external tool execution or automatic update service.
* Python pin audit and npm production audit reported no known findings. Ruff reported no added baseline violations. Independent advisory review found [CVE-2026-82035](https://github.com/advisories/GHSA-434w-92hw-f2m3) in the PyMuPDF CLI for the pinned wheel. RAG-PDF uses library calls and never invokes the affected CLI. The portable build omits the CLI and generated launchers, and the artifact verifier rejects them. Source environments still contain the upstream CLI. Avoid its font extraction on untrusted documents. Qualify a patched wheel including the [upstream changes](https://pymupdf.readthedocs.io/en/latest/changes.html) against the Python support floor and extraction suite before distribution. Automated scans do not establish absence of vulnerabilities in native dependencies. See [redistribution assessment](redistribution.md).

The API 35 repeat after a forced process stop again passed sharing, rotation, saved-page return and Keystore recovery. The app process measured 122,634 KiB PSS after MiniLM indexing, including the activity, SQLite, instrumentation and runtime. This is a sample, not a peak or isolated model cost.

The offline secret check inspected local Git objects including unreachable entries, both provider credential values in UTF-8 and UTF-16LE, common token and private-key patterns, the evaluation files and nested ZIP members. No exact match or confirmed credential was found. Investigated pattern hits included synthetic private-key headers without key material and a historical binary false positive. This does not establish absence of all secrets, encoded values or objects outside the local clone.

## Installation and remaining release gates

### Windows x64

Automatic approval review previously rejected launching the ordinary RAG-PDF.exe. The checkpoint records a policy block without a more specific reason. That restriction was respected. The isolated smoke host uses temporary storage and a separate build flag. It cannot certify the ordinary launch path. A Windows clean image, trusted release signature and upgrade verification are still required. [MSIX signing](https://learn.microsoft.com/en-us/windows/msix/package/signing-package-overview) would require a trusted publisher identity, package identity and testing of data location and uninstall behavior. No installer, signing purchase, sideloading workaround or automatic updater is included.

1. After resolving [redistribution](redistribution.md), use a disposable clean Windows x64 profile with .NET Framework 4.8 and [Evergreen WebView2 Runtime](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution). Leave Python, npm, GPU tools and Ollama absent. Verify the ZIP hash. Extract the entire archive into a new directory. Record any trust warning and stop on an OS or policy block.
2. Where permitted, open RAG-PDF.exe normally. Confirm one window, no external browser, rejection of an unauthenticated request to port 5197, and no second writer on a second launch. Choose Settings → Search → Keyword search only. Import examples/demo/Orbit_Field_Notes.pdf by picker and then drag the same file. Expect one document. Find 184 watts, verify page 1, zoom and save a passage.
3. Close and reopen. Check the book, saved passage, reading position and settings. If installing a compact model, approve the download explicitly. For API testing use only a separately authorized test account and synthetic inputs. Check key replacement and removal without exposing values. Verify cloud source, cancellation and usage independently of Ollama. Test externally started and app-owned Ollama separately. External processes must survive app shutdown.
4. Close the app. Check for leftover children and port 5197. Back up Library and State together from `%LOCALAPPDATA%\RAG-PDF`. Keep the source launcher's data separate. Extract the upgrade alongside the previous folder and repeat the checks. For rollback restore a matched data backup into an empty location with its corresponding build. Never run concurrent engines on one library. Remove only the extracted program directory to uninstall. Verify that data remains. See [backup and recovery](v1-review.md#install-and-recover).

### Android physical evaluation

1. Use an Android 15 or later ARM64 test device with space for the APK, document copies and indexes. Verify the ARM64 hash. Install the local debug build using the package installer or `adb -s SERIAL install -r RAG-PDF-arm64-debug.apk`. It is app.ragpdf.debug, versionCode 3, versionName 1.0.2. Retaining data requires the same package and signing key. Stop on a signature mismatch. Uninstall removes the private library. There is no supported mobile export. Use synthetic fixtures.
2. In airplane mode, import the sample with the picker and through a file manager's Share action. Remove the original test copy from the source provider and confirm that the app-owned copy still opens after restart. Verify duplicate detection, page count, pinch, double-tap, pan, rotation, system Back, keyboard, insets, large text and TalkBack.
3. Use Find → Save, enter a study question, open Notebook → Study and reveal the quote. Save a second document's passage, choose Compare and select both. Follow each source and return. Confirm the highlight and page. Verify removal only after confirmation. Compare presents saved text without making a provider call.
4. With explicit download consent choose Index → MiniLM. Disconnect and compare exact and synonym searches. Cancel a rebuild and check the previous search space. Interrupt import, repeat it and verify recovery. Test a corrupt PDF, a scanned document, a long book and low storage. The app bounds imports to 64 MiB and 500 pages, and vector builds to 5,000 passages. No OCR guarantee.
5. Only with separate API authorization, configure answers, embeddings and images independently in Models. Verify a passage and a cropped region before sending. Check a lost connection, a quota response, rotation while waiting and credential replacement after process death. Test battery, heat, memory pressure, update from the preceding signer and return from background. Record device, OS, ABI and observed failures. No device results are inferred from x86 execution.

### Reproduction

Use the [source setup](../../README.md#quick-start), test environment, compact requirements and psutil. Keep disposable fixtures and browser recordings separate from the real library. Run these commands individually from the repository root on Windows. Do not run the Windows smoke and extracted-engine checks concurrently.

```powershell
python -m pytest -q tests/product
python scripts/check_ruff_baseline.py
python -m pip_audit -r requirements.txt -r requirements-compact.txt --no-deps --disable-pip
npm.cmd --prefix frontend audit --omit=dev
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend test -- --reporter=dot
npm.cmd --prefix frontend run test:e2e
python -m scripts.product_probe --reader
python -m scripts.retrieval_qualification --paper .local-temp/attention.pdf --encoders .local-temp/encoders
./desktop/build.ps1 -Smoke
./desktop/build.ps1
python -m scripts.desktop_probe EXTRACTED_DIRECTORY --encoders .local-temp/encoders
python -m scripts.desktop_probe EXTRACTED_DIRECTORY
gradle -p android -PtargetAbi=x86_64 :app:lintDebug :app:assembleDebug :app:assembleDebugAndroidTest
gradle -p android -PtargetAbi=arm64-v8a :app:lintDebug :app:assembleDebug
python scripts/verify_distribution.py (Get-ChildItem .local-temp/v1-final/RAG-PDF*).FullName
```

Start `python scripts/observe_smoke.py` in a second terminal just before the smoke build. The hosted build uses the same Vite assets and retains the existing [pairing boundary](hosted.md). Recording the browser flow requires an existing .local-temp/v1-final directory, Playwright video support and RAG_PDF_RECORD=1 for the focused test with `-- --grep "fresh library"`. No files are deployed. The offline evaluator expects preinstalled model folders and the paper with SHA-256 bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697. Only the hash and relevance judgments are tracked.

For Android use JDK 17, Gradle 9.9.4 and SDK 37.2. Each ABI build writes app-debug.apk in android/app/build/outputs/apk/debug. Copy and rename it before building the next ABI. Install the x86_64 APK and the corresponding androidTest/debug/app-debug-androidTest.apk on a disposable emulator. Run `adb shell am instrument -w app.ragpdf.debug.test/app.ragpdf.CheckReader` and repeat with `-e rotate true` before the component on a rotation-capable image. Require PASS and MiniLM timings for semantic coverage. The instrumentation imports synthetic files into the debug library. Keep it off personal devices. Use apksigner verify --verbose, zipalign -c -P 16 4 and the archive checks above for each build.

### Open work

**Blocked** by external acceptance or authorization are the distribution license decision, ordinary Windows launch, clean-machine and installer qualification, trusted production signing, physical Android measurements, further live inference and production deployment. **Partial** areas include multilingual and no-answer reliability, Android real network behavior, native share interoperability with third-party file managers, long-running work during process death, parser stress testing, screen-reader coverage, runtime ownership races and independent human security review. **Not implemented** are a trusted installer, mobile offline generation, mobile model streaming, the desktop figure catalog on mobile, automated mobile study scheduling, generated mobile comparison tables, secure cross-platform archive transfer, standalone cloud browser operation, automatic idle shutdown and full persistent keychain support outside Windows and Android.
