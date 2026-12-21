# Android design qualification

The 19 December evaluation builds at 55187c2 extend the 52a329a redesign. The [V1 qualification](v1-final.md) covers Windows, the browser, prior provider tests and release gates. No live inference, model discovery, paid calls, deployment or publishing in this pass.

## Conversation workspace (versionCode 10)

New chat works with an empty library. Choose an answer provider and model first. Android supports OpenAI, Gemini, Groq, xAI, OpenRouter and Anthropic. Tap the document icon to attach up to six PDFs. Changing the attachment list starts a fresh transmission context, while earlier turns stay visible. Attached questions use one local match per document and ask for confirmation. If any source lacks a match, the app sends nothing. Source buttons identify supplied evidence. They do not establish that every claim is supported.

The chat history button opens local search. Conversation options rename or remove a chat. SQLite schema 1 migrates previous per-book answers transactionally, preserves document and Notebook records and checkpoints streaming text. A new process marks unfinished turns interrupted. It never resumes a paid request automatically. Removing a PDF keeps prior excerpts and messages. Delete those separately to remove retained text.

Settings separates answer, vision and embedding slots. Recent completed turns in the same context may be sent to a newly selected provider. Optional written preferences are included only when enabled. Local MiniLM is for retrieval. This build has no on-device answer model, Ollama service manager, developer API listener or arbitrary custom URL field. The desktop custom endpoint requires an operator-approved loopback port. Android does not relax its HTTPS policy to reach that service.

On a disposable test emulator, run CheckReader with `-e chat fresh` before importing anything, then `-e chat ci` and `-e chat resume` in separate processes. These instrumentation flows write synthetic credentials and documents. Never use them on a personal library.

## Design and scope

Previously Reader constructed screens directly from platform buttons and text views. Fixed rows mixed document actions with app navigation. The single light activity had no connection to the desktop token files. A WebView bridge would duplicate privileged document and credential interfaces. A Compose migration would require another rendering stack and rework of the working page and instrumentation views. The app retains native Views, SQLite, the isolated PdfRenderer service, ONNX Runtime and Android Keystore. A small Folio activity base now owns styling, adaptive surfaces, dialogs, focus treatment, insets, Back and motion.

Gradle's folioResources task reads frontend/src/product/styles/tokens.css, ui/Icon.tsx under the same product directory and public/favicon.svg under frontend. Build the Android project from a full checkout. No Node task or runtime web bridge is required. The APK includes the original three fonts and their OFL files. The generator checks both theme sections, units, required icon names and geometry assumptions, the logo structure and the three desktop font references and notices. A missing color, renamed icon, wrong gutter unit or empty font notice must fail `folioResources`. The distribution verifier compares the packaged fonts and OFLs with the checkout. These checks detect incompatible inputs. Review deliberate visual changes on both platforms.

| Desktop reference | Native translation |
| --- | --- |
| Desk, sheet, secondary surface | Light #e7e5df / #ffffff / #f7f6f3 and dark #0b0b0d / #19191c / #1f1f23. Paper stays white. |
| Instrument Sans, Newsreader and IBM Plex Mono | 400, 550 and 670 sans for controls and headings, 450 serif for passages and questions, mono page counts. Sizes in sp. |
| 8 px gutter, 14/10/7 px corners, 56 px header | Corresponding dp tokens. Hairline rules, outline focus, ink primary actions, lime evidence and selected-source accents. |
| Rail, reader and conversation panes | Four destinations below 620 dp, side rail at 620 dp. The PDF replaces global navigation. Conversation gets a full screen with a source sheet and explicit return to the original page. |
| Source chips, selection and menus | Preview the original page, open it at the highlight or dismiss without leaving the conversation. Select text via Page text, save it or use Android sharing. Copy references from passage options. |
| Study and Compare | Show document context before reveal. Keep the source jump after reveal. Pair passages in selection order and show a shared question once. Wide layouts put the passages alongside each other. |
| Model and data settings | Separate answers, cloud embeddings and image configuration. Index belongs to a PDF. API keys enter a password field inside a secure window. New provider forms can be viewed with no credentials. |
| Timing | 120/200 ms transitions move at most 12 dp. Respect Android's animator setting. Page turns require a horizontal fling at base zoom. Pinch and double-tap use the existing bitmap. |

## Android minimum

**Android 14 (API 34)** is the evaluation floor for arm64-v8a and x86_64. Target SDK 37. Android 15 and later use [PdfRenderer.Page](https://developer.android.com/reference/android/graphics/pdf/PdfRenderer.Page) for text, coordinates, search and rendering. The text methods on that class originally set the floor at 35.

On 14, [PdfRendererPreV.Page](https://developer.android.com/reference/android/graphics/pdf/PdfRendererPreV.Page) needs S extension 13. The API 34 Google APIs emulator reported extension 7. Use the same platform rasterizer and [PdfiumAndroid](https://github.com/johngray1965/PdfiumAndroidKt) 2.0.3 for character extraction, line bounds and match rectangles on 34. Both parsers stay in the unexported isolated service, with a duplicated read-only descriptor, page count check, input and output bounds and watchdog. Only text and geometry or validated page pixels cross the pipe. The existing index and its embedding identity stay intact. The extra native code costs about 10 MB on ARM64 and 16 MB on x86_64. Review PDFium updates, transitive notices, complex scripts, reading order and rotated/cropped files before public distribution. Text-only indexing still requires a usable text layer.

Android 13 meets several API prerequisites below but has no qualifying install or parser results here. Android 12 additionally needs code changes. Both remain unsupported.

* AES-GCM with [KeyGenParameterSpec](https://developer.android.com/reference/android/security/keystore/KeyGenParameterSpec) is available from API 23. The installed ONNX Runtime Android 1.23.2 AAR declares minSdk 24. Neither sets the current floor. Keep provider-bound credentials and signed ABI checks.
* Private files, SQLite, the document picker and foreground executor work predate Android 12. Work can still be interrupted. The typed share extra and binder-specific Parcel factory need API 33. URI grants must still be checked.
* Native Views, variable fonts and WindowInsets.Type for bars, keyboard and cutouts are available by API 30. [Predictive Back callbacks](https://developer.android.com/reference/android/window/OnBackInvokedCallback) need 33. Android 12 would also require compatible Back, parcel and typed-extra handling.

## Acceptance checks

**VersionCode 6.** x86_64 API 34 and 35 passed CheckReader in both modes, including the 100-page import, offline MiniLM, corrupt and duplicate inputs, source geometry, pinch, draft, rotation, recreation, saved state and synthetic Keystore recovery. The 34 emulator ingested the 15-page Attention paper in 1,615 ms and highlighted first-page matches. On 35, upgrading the three-document test library retained the existing theme and archive. API 34 now applies insets once, with transparent system bars. All devices use a shared-artwork adaptive icon. Small heaps below 192 MiB cap full-page rasters at 1536 px instead of 2048 px.

**VersionCode 5.** On the API 35 host GPU emulator, both rotation and activity recreation passed CheckReader, including a zoomed and panned source with a pending Find query. The previous APK lost both. The test checks page identity, bitmap opacity, normalized center and zoom. The second run recovered the synthetic Keystore value. Offline MiniLM load plus index took 498 and 207 ms. Cancellation plus rank took 14 and 5 ms. Also inspected Library, Notebook, Study, Compare, Settings, both themes, a citation jump and an unsaved study question through landscape and back. A theme switch now keeps the outer gutter.

Reader zoom is relative to the fitted page. The center is constrained to the new viewport. Find, Library filter, conversation, excerpt question and image question have explicit draft state. A restored image question uses the original normalized crop. Recreation does not submit anything. Keys and unfinished model configuration are intentionally excluded. Arbitrary process death, cursor and selection restoration, and every transient dialog are outside this check.

**Previous redesign qualification on an emulator.** Android 15 API 35 default x86_64 image, AVD ragpdf-phone. Installed the previous debug APK before the first in-place upgrade. Repeated replacement installs preserved the synthetic library and appearance settings. The final standalone APK was also installed from the delivery folder. No schema change. Debug credentials were synthetic and used only in instrumentation. The two survey PDFs, notes and prior conversation in the walkthrough come from androidTest/FieldNotes. No fixture or test credential was found in the application DEX.

* Captured 1080 × 2340 at 440 dpi, landscape, simulated 320 dp width with 130% text and animations disabled, and a 720 dp wide layout. Checked system Back through sheets, keyboard, source and history, results restoration after rotation, a real long press and native selection toolbar, page turns, chart zoom, cropping, notebook options, card reveal and both Compare layouts.
* Verified the native picker and failure recovery with a malformed file followed by a 300-page synthetic PDF. The indexing capture shows page 133. The permitted Windows smoke run reached Settings in 3980 ms and reported Reader at 5815 ms. Its second capture still showed Settings, so the sheet uses the previous verified Windows reader and web evidence captures.
* Visual fixes included the compact Import control to avoid a broken wordmark, shortened search results with full expansion, contextual Study prompts, restoring materialized results without resending a query, and numeric page lookup for the FTS4 text sheet. Android's window manager confirmed SECURE for the key entry sheet. No real key was entered. The app retains provider-specific discovery and separate model slots.
* Reader accessibility hierarchy showed names on all ten clickable elements. The nine toolbar controls occupied at least 132 × 132 px at 440 dpi (48 dp). Focus, font scaling, soft-keyboard search and dismissal, disabled animation and action labels were checked. Calculated primary text contrast was 17.72 and 15.01 to one in light and dark. Muted text on tertiary surfaces was 6.26 and 5.60. Full TalkBack, Switch Access, every text scale, OEM keyboards and physical predictive Back remain unverified.
* Two complete CheckReader passes, first with rotation and then activity recreation. Both passed sharing, import and duplicate handling, invalid PDF, keyword search, real geometry, selectable page text, accessibility zoom, two-pointer pinch, Notebook, Study, Compare, mocked generation, image and embedding contracts, quota and disconnect handling. The second pass decrypted the previous test key. MiniLM used the existing pinned test weights and passed cancellation, semantic and hybrid ranking. The two import times were 559 and 219 ms. The two 100-page fixtures took 194 and 151 ms. MiniLM load and build took 340 and 192 ms, cancellation plus rank 23 and 3 ms, loaded PSS 125932 and 121543 KiB.

## Performance

Single samples on this Windows host. For the original measurements use the same synthetic two-PDF library, force-stop the app and run adb shell am start -W app.ragpdf.debug/app.ragpdf.Reader. Sample dumpsys meminfo after two seconds. Press Home and start again to measure the task return wait. Reset dumpsys gfxinfo app.ragpdf.debug before each journey and read the same command without reset after it. Recording was off. Reader includes two page swipes, double tap, pan, visible-area preview, conversation, source preview, open and return. Results use four vertical swipes after searching for watts. The two rendering runs used the same data recipe and APK. Results were dark on SwiftShader and light on host GPU. Do not attribute the difference to a code optimization.

| Metric | SwiftShader | RTX 3050 host graphics |
| --- | ---: | ---: |
| Cold launch / task return wait, ms | 1399 / 42 | 1074 / 88 |
| Library / reader PSS, KiB | 56154 / 87006 | 56035 / 86507 |
| Reader median / p95, ms | 34 / 113 | 20 / 53 |
| Reader janky frames | 88 / 205 | 52 / 244 |
| Scroll median / p95, ms | 57 / 85 | 17 / 19 |
| Scroll janky frames | 71 / 120 | 5 / 205 |

### Matched reader measurements

The comparison at 52a329a used three force-stopped runs per build on the same API 35 AOSP x86_64 phone, RTX 3050 host GPU, 1080 × 2340 at 440 dpi, light theme and normal animations. The Ridge and Valley surveys and the 300-page archive were present on all runs. Open Ridge page 1, reset gfxinfo, swipe forward and back, double tap and pan, preview the crop, dismiss, open Conversation, preview page 2, open the source, return to Conversation and then the PDF. Search for watts, reset again and swipe twice each way. No screen recording. Take the process summary once per run. The window block repeats part of it.

| Workload | Previous p95 per run, ms | Updated p95 per run, ms | Previous janky / total | Updated janky / total |
| --- | --- | --- | ---: | ---: |
| Reader | 46, 53, 53 | 34, 30, 32 | 155 / 645 | 95 / 670 |
| Results | 34, 34, 36 | 18, 18, 18 | 42 / 493 | 12 / 518 |

The median reader p95 fell from 53 to 32 ms. See `benchmarks/android-frames.csv` for raw counts and a separate run before the final gutter fix. Reader slow UI counts fell from 64 to 14 and slow bitmap uploads from 9 to 1. The page controls stay mounted across turns. Covers are rendered at a 300 px limit in the isolated process. The last validated page is reused only for identical document, page and highlight data. Crop scaling and bitmap preparation run on the worker. Source sheets reserve their final space, retaining the entry motion. A single survey page is 1260 × 1770 ARGB pixels, so this avoids another 8.92 MB transfer when opening its citation. Counts are observations across combined changes. Host load and emulator pacing vary. The earlier 52/244 sample is historical. Text selection still depends on the PDF text layer, repeated terms can match more than once and physical smoothness remains open.

The versionCode 6 repeat on the same API 35 host and library gave reader p95 of 30, 40 and 27 ms, with 96 janky frames of 654. Scroll p95 was 18 ms on all three runs, with 12 janky frames of 516. The reader median moved from 32 to 30 ms with similar jank. Treat that small difference as run variability. An initial run opened the archive instead of Ridge and was discarded after checking its empty results.

## Installation and reproduction

In `downloads/` compare the APKs against SHA256SUMS.txt. Both evaluation APKs use the debug identity. VersionCode 7 adds independent protected provider profiles including xAI answers. VersionCode 6 device and rendering results above are historical. Production requires a separately authorized signing identity.

Use Android 14 or newer. Choose ARM64 for a compatible phone and x86_64 for the tested emulator. Transfer the matching APK and open it in the system installer or run the following from downloads/Android, replacing SERIAL with the intended test device. The debug signer SHA-256 is 945a34c5fdef798eee9719265f2e16838c3faeefd0ddb69abbd9fb3c1633df36. The design baseline used versionCode 10. Current evaluation builds use versionCode 11 and versionName 1.1.0. An upgrade requires a matching signer. Stop on a signature conflict. Uninstalling or clearing app data deletes the local library.

```powershell
Get-FileHash .\RAG-PDF-arm64-debug.apk -Algorithm SHA256
adb -s SERIAL install -r .\RAG-PDF-arm64-debug.apk
```

Build with the JDK, SDK and Gradle commands in [V1 qualification](v1-final.md). Each split build verifies the APK and stages it in downloads/Android with the checksum manifest in downloads/. On a disposable AVD install the x86_64 application and matching app-debug-androidTest.apk. Set ANDROID_SERIAL to that AVD. For the semantic checks, place the verified MiniLM model and vocabulary in private files/mini.onnx and files/vocab.txt as in the existing test setup. Verify the PASS message includes MiniLM timings. Run the survey seed on a separate fresh test profile. The instrumentation commands modify the test library.

```text
adb shell am instrument -w -e rotate true app.ragpdf.debug.test/app.ragpdf.CheckReader
adb shell am instrument -w app.ragpdf.debug.test/app.ragpdf.CheckReader
adb shell am instrument -w -e visual true app.ragpdf.debug.test/app.ragpdf.CheckReader
adb shell am start -W app.ragpdf.debug/app.ragpdf.Reader
```

Under `evidence/`, see before-after.png, comparison.png, desktop, before, light, dark and sizes. The new source-sheet, source-reader, restored-question and archive-reader stills supplement the redesign walkthrough. The three retained emulator recordings cover the survey in both themes (android.mp4), a retry and long import (import.mp4), and saving to Notebook (save.mp4). The earlier and later fixtures differ. The mobile redesign walkthrough uses synthetic data. The later paper captures use the public Attention paper. Variable frame rate clips are unsuitable for benchmarking. See `benchmarks/` for the measurements.

**Physical acceptance remains open.** Upgrade a matching test install with a known library. Verify stored passages and conversations, open a PDF via Files and Share, zoom a chart, search, rotate on results, select a passage, return from its highlight and repeat after process death. Check TalkBack order, enlarged text, gesture Back, dark mode, keyboard, scrolling and heat on a long document. Use synthetic data in this debuggable package. No new provider calls are authorized by this procedure. The Windows installation, redistribution, signing and provider gates in the earlier report remain unchanged.

## Design completion pass (versionCode 10)

Native technical rendering, the sheet footer fix, the home states, the wide-screen history pane, the Library, Notebook, Study, Compare passages, Fact table and Settings screens and reviewable consent were qualified together. The journeys that carry this are `ChatJourney` modes `sheet`, `shots-math`, `shots-home`, `shots-work` and `tour`, plus `Layout.problems`, which fails a run on broken words, clipped controls and touch targets under 48 dp. They ran on API 35 and API 34 emulators across phone, compact, 2x font scale, landscape, tablet and dark configurations. No physical device or TalkBack run exists. An in-place upgrade from versionCode 9 kept the database dump, preferences and protected key unchanged.

### What Study does, and what it does not

Study on Android is local. Study walks the saved notebook questions: it shows the question, reveals the saved passage on request and records Known or Again per entry in the local `review` table, which keeps only the latest answer. "Make cards" cuts cloze cards from the saved passages on the device. Nothing implies a generated deck or a schedule.

Left for a later pass, in the order they matter: model-written questions and cards with an explicit consent boundary, due dates and spaced intervals (the table has no date or interval, so this needs a migration), resuming a session after the app is closed, and editing or deleting single cards. Desktop Study already has due dates and ratings, so Android should take that state shape rather than invent another.

### Consent

Settings > Privacy > Remembered consent lists each provider with the scope it was granted for, general chats and chats with documents. Forget removes it, and the next send asks again. Replacing or deleting a provider key also forgets that provider. Cloud embedding and whole-document upload keep their own confirmations. Mocked-provider payload assertions for the consent path remain a gap.
