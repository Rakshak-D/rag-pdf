# Android design qualification

The Android build at 1a24df8 follows the [V1 checkpoint](v1-final.md) at 50f3332. The earlier report still governs the other platforms, provider evidence and release blockers. These are local evaluation builds. No live inference, paid calls, model discovery, deployment or publishing occurred in this pass.

## Design and scope

Previously Reader constructed screens directly from platform buttons and text views. Fixed rows mixed document actions with app navigation. The single light activity had no connection to the desktop token files. A WebView bridge would duplicate privileged document and credential interfaces. A Compose migration would require another rendering stack and rework of the working page and instrumentation views. The app retains native Views, SQLite, the isolated PdfRenderer service, ONNX Runtime and Android Keystore. A small Folio activity base now owns styling, adaptive surfaces, dialogs, focus treatment, insets, Back and motion.

Gradle's folioResources task reads frontend/src/product/styles/tokens.css, ui/Icon.tsx under the same product directory and public/favicon.svg under frontend. Build the Android project from a full checkout. No Node task or runtime web bridge is required. The APK includes the original three fonts and their OFL files. The importer supports the current CSS variables and path format. Review the generated Android resources when changing that syntax.

| Desktop reference | Native translation |
| --- | --- |
| Desk, sheet, secondary surface | Light #e7e5df / #ffffff / #f7f6f3 and dark #0b0b0d / #19191c / #1f1f23. Paper stays white. |
| Instrument Sans, Newsreader and IBM Plex Mono | 400, 550 and 670 sans for controls and headings, 450 serif for passages and questions, mono page counts. Sizes in sp. |
| 8 px gutter, 14/10/7 px corners, 56 px header | Corresponding dp tokens. Hairline rules, outline focus, ink primary actions, lime evidence and selected-source accents. |
| Rail, reader and conversation panes | Three destinations below 620 dp, side rail at 620 dp. The PDF replaces global navigation. Conversation gets a full screen with a source sheet and explicit return to the original page. |
| Source chips, selection and menus | Preview the original page, open it at the highlight or dismiss without leaving the conversation. Select text via Page text, save it or use Android sharing. Copy references from passage options. |
| Study and Compare | Show document context before reveal. Keep the source jump after reveal. Pair passages in selection order and show a shared question once. Wide layouts put the passages alongside each other. |
| Model and data settings | Separate answers, cloud embeddings and image configuration. Index belongs to a PDF. API keys enter a password field inside a secure window. New provider forms can be viewed with no credentials. |
| Timing | 120/200 ms transitions move at most 12 dp. Respect Android's animator setting. Page turns require a horizontal fling at base zoom. Pinch and double-tap use the existing bitmap. |

## Acceptance checks

**Verified on an emulator.** Android 15 API 35 default x86_64 image, AVD ragpdf-phone. Installed the previous debug APK before the first in-place upgrade. Repeated replacement installs preserved the synthetic library and appearance settings. The final standalone APK was also installed from the delivery folder. No schema change. Debug credentials were synthetic and used only in instrumentation. The two survey PDFs, notes and prior conversation in the walkthrough come from androidTest/FieldNotes. No fixture or test credential was found in the application DEX.

* Captured 1080 × 2340 at 440 dpi, landscape, simulated 320 dp width with 130% text and animations disabled, and a 720 dp wide layout. Checked system Back through sheets, keyboard, source and history, results restoration after rotation, a real long press and native selection toolbar, page turns, chart zoom, cropping, notebook options, card reveal and both Compare layouts.
* Verified the native picker and failure recovery with a malformed file followed by a 300-page synthetic PDF. The indexing capture shows page 133. The earlier desktop and Android PNGs and both clips in .local-temp/v1-final were reviewed. The permitted Windows smoke run reached Settings in 3980 ms and reported Reader at 5815 ms. Its second capture still showed Settings, so the sheet uses the previous verified Windows reader and web evidence captures.
* Visual fixes included the compact Import control to avoid a broken wordmark, shortened search results with full expansion, contextual Study prompts, restoring materialized results without resending a query, and numeric page lookup for the FTS4 text sheet. Android's window manager confirmed SECURE for the key entry sheet. No real key was entered. The app retains provider-specific discovery and separate model slots.
* Reader accessibility hierarchy showed names on all ten clickable elements. The nine toolbar controls occupied at least 132 × 132 px at 440 dpi (48 dp). Focus, font scaling, soft-keyboard search and dismissal, disabled animation and action labels were checked. Calculated primary text contrast was 17.72 and 15.01 to one in light and dark. Muted text on tertiary surfaces was 6.26 and 5.60. Full TalkBack, Switch Access, every text scale, OEM keyboards and physical predictive Back remain unverified.
* Two complete CheckReader passes, first with rotation and then activity recreation. Both passed sharing, import and duplicate handling, invalid PDF, keyword search, real geometry, selectable page text, accessibility zoom, two-pointer pinch, Notebook, Study, Compare, mocked generation, image and embedding contracts, quota and disconnect handling. The second pass decrypted the previous test key. MiniLM used the existing pinned test weights and passed cancellation, semantic and hybrid ranking. The two import times were 559 and 219 ms. The two 100-page fixtures took 194 and 151 ms. MiniLM load and build took 340 and 192 ms, cancellation plus rank 23 and 3 ms, loaded PSS 125932 and 121543 KiB.

## Performance

Single samples on this Windows host. Use the same synthetic two-PDF library, force-stop the app and run adb shell am start -W app.ragpdf.debug/app.ragpdf.Reader. Sample dumpsys meminfo after two seconds. Press Home and start again to measure the task return wait. Reset dumpsys gfxinfo app.ragpdf.debug before each journey and read the same command without reset after it. Recording was off. Reader includes two page swipes, double tap, pan, visible-area preview, conversation, source preview, open and return. Results use four vertical swipes after searching for watts. The two rendering runs used the same data recipe and APK. Results were dark on SwiftShader and light on host GPU. Do not attribute the difference to a code optimization.

| Metric | SwiftShader | RTX 3050 host graphics |
| --- | ---: | ---: |
| Cold launch / task return wait, ms | 1399 / 42 | 1074 / 88 |
| Library / reader PSS, KiB | 56154 / 87006 | 56035 / 86507 |
| Reader median / p95, ms | 34 / 113 | 20 / 53 |
| Reader janky frames | 88 / 205 | 52 / 244 |
| Scroll median / p95, ms | 57 / 85 | 17 / 19 |
| Scroll janky frames | 71 / 120 | 5 / 205 |

The survey files occupied 100 KiB and databases 276 KiB in this run. Emulator frame pacing remains uneven, especially during page and window changes. No physical smoothness, peak memory, battery or thermal claim. Zoom and pan reset on rotation. Unsaved sheets and draft fields may close during recreation. Text selection uses extracted text and depends on the PDF text layer. Matching the same words can mark multiple occurrences. The conversation recording demonstrates an existing local answer. Real provider traffic and new live answers were outside this authorization.

## Installation and reproduction

In .local-temp/mobile/delivery, verify the SHA-256 against the table and SHA256SUMS.txt. Check the signer with apksigner verify --verbose --print-certs. Both APKs passed Android v2 signature verification, zipalign -c -P 16 4, distribution archive/ELF checks and lint with no issues. They contain identical DEX and different ABI-specific ONNX libraries. A pattern scan of both unpacked APKs and the new patch found no Gemini, Groq, sk-prefixed keys or private key headers. This is a limited check. No production signature is present.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| RAG-PDF-arm64-debug.apk | 22787014 | 1db95288279c71ed06134680ad0769a50766d965cfa6f24809386a2d022a194f |
| RAG-PDF-x86_64-debug.apk | 26735585 | ff9a800dce1e9deb5e5f46e61d19a06f9702e609312e2ff141cbeb80c48b6066 |

Use Android 15 or newer. Choose ARM64 for a compatible phone and x86_64 for the tested emulator. Transfer the matching APK and open it in the system installer or run the following from the delivery directory, replacing SERIAL with the intended test device. The debug signer SHA-256 is 945a34c5fdef798eee9719265f2e16838c3faeefd0ddb69abbd9fb3c1633df36. Package app.ragpdf.debug advances to versionCode 4, versionName 1.0.3. An upgrade requires a matching signer. Stop on a signature conflict. Uninstalling or clearing app data deletes the local library.

```powershell
Get-FileHash .\RAG-PDF-arm64-debug.apk -Algorithm SHA256
adb -s SERIAL install -r .\RAG-PDF-arm64-debug.apk
```

Build with the JDK, SDK and Gradle commands in [V1 qualification](v1-final.md). Copy each ABI output before building the next one. On a disposable AVD install the x86_64 application and matching app-debug-androidTest.apk. Set ANDROID_SERIAL to that AVD. For the semantic checks, place the verified MiniLM model and vocabulary in private files/mini.onnx and files/vocab.txt as in the existing test setup. Verify the PASS message includes MiniLM timings. Run the survey seed on a separate fresh test profile. The instrumentation commands modify the test library.

```text
adb shell am instrument -w -e rotate true app.ragpdf.debug.test/app.ragpdf.CheckReader
adb shell am instrument -w app.ragpdf.debug.test/app.ragpdf.CheckReader
adb shell am instrument -w -e visual true app.ragpdf.debug.test/app.ragpdf.CheckReader
adb shell am start -W app.ragpdf.debug/app.ragpdf.Reader
```

The delivery directory contains comparison.png, before-after.png, original screenshots by layout under evidence, and three device recordings decoded through their last frames. android.mp4 covers the survey workflow in both themes (747 frames, last frame at 58.63 s). import.mp4 covers retry and the 300-page archive (290 frames, 13.39 s). save.mp4 continues from those results into Notebook (86 frames, 7.07 s). The numbered page text, graphs and answers are synthetic. Captures span the implementation pass. The before shots use different test documents. No credential-entry screenshot is included. Screen recording is variable-frame-rate and unsuitable for benchmarking.

**Physical acceptance remains open.** Upgrade a matching test install with a known library. Verify stored passages and conversations, open a PDF via Files and Share, zoom a chart, search, rotate on results, select a passage, return from its highlight and repeat after process death. Check TalkBack order, enlarged text, gesture Back, dark mode, keyboard, scrolling and heat on a long document. Use synthetic data in this debuggable package. No new provider calls are authorized by this procedure. The Windows installation, redistribution, signing and provider gates in the earlier report remain unchanged.
