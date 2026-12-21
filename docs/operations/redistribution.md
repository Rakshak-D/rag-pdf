# RAG-PDF redistribution review

## Candidate provenance on 21 December 2026

- Debug and release resolve PdfiumAndroid, API and core 2.0.3. The [wrapper](https://github.com/johngray1965/PdfiumAndroidKt/tree/92e6e42e2b886eb238a03b3574507b3d926e5cb5) carried Chromium 6322 from 2024. Its upstream binaries predate subsequent [PDFium security fixes](https://chromereleases.googleblog.com/2026/06/stable-channel-update-for-desktop.html). That does not establish applicability of any specific Chrome advisory to an Android build without V8 or XFA.
- The Android 14 isolated reader now uses the [Chromium 8218 Android binaries](https://github.com/bblanchon/pdfium-binaries/releases/tag/chromium%2F8218), version 161.0.8218.0 built on 20 December 2026. See the [upstream revision](https://pdfium.googlesource.com/pdfium/+/5eeb6e4bd09f3bc1823edf9e27b3ef61bfb31025). The platform PDF implementation on newer Android remains unchanged. Both Android packages retain the same JNI interface.
- [android_pdfium.py](../../scripts/android_pdfium.py) verifies the release archive and shared object for each CPU, plus the upstream packager license and 23 license files. All 24 files ship unchanged under assets/notices/pdfium-8218 in both APKs and in the release notices. The archive SHA-256 values are `a6c7d074a41e049d61b6ca748fa87baed9da92db2e70f66e84cfd371db425aa3` for android-arm64 and `938d8a941e280c494900a64c81e9b3bb184a71774c02db9973d0040ac38c03b2` for android-x64. Gradle checks the actual packaged bytes after merging. Recheck notices, compatibility, isolation and device tests on every parser update.
- Both archives specify these args.gn values. Set target_cpu to x64 for the emulator.

```gn
clang_use_chrome_plugins = false
default_min_sdk_version = 23
enable_rust = true
is_component_build = false
is_debug = false
pdf_enable_v8 = false
pdf_enable_xfa = false
pdf_is_standalone = true
pdf_use_partition_alloc = false
target_cpu = "arm64"
target_os = "android"
treat_warnings_as_errors = false
use_mold = false
```

- The [WebView2 SDK package](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4402.50) specifies LICENSE.txt in its NuGet manifest. Its three-clause terms permit binary redistribution with notice, conditions, disclaimer and no implied endorsement. The build copies Microsoft.Web.WebView2.Core.dll, Microsoft.Web.WebView2.WinForms.dll and the x64 WebView2Loader.dll and includes LICENSE.txt and NOTICE.txt. Evergreen remains a separate system prerequisite. All three payload hashes are checked against the SDK. The permissive SDK terms do not grant rights to redistribute a separate browser runtime. See [Evergreen distribution](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution).
- PyMuPDF's pinned source declares both version_p and version_mupdf as 1.28.2. The Windows build uses the prebuilt ABI3 wheel. The [cp310-abi3-win_amd64 wheel](https://pypi.org/project/pymupdf/1.28.2/#files) has SHA-256 `ebd244918798502d7b4504c90410d1711a4d7675a32584ca30f1bab419ecbffe`. The verifier hashes the 117 retained wheel members, excluding the removed CLI, rewritten RECORD and installer metadata. All 84 shared MuPDF headers match the pinned source line for line. Six generated bindings headers are additional. The notices archive collects 36 thirdparty files from that MuPDF source including codec and font license texts, and native-inventory.json identifies shipped native payloads. A source directory alone does not prove static linkage.
- To rebuild from the archive, check BUILD.json and extract the tree under rag-pdf. Follow [the clean build instructions](release.md). To build the parser separately, unpack both upstream tarballs, set PYMUPDF_SETUP_MUPDF_BUILD to the absolute extracted mupdf-1.28.2-source directory, enter the extracted pymupdf-1.28.2 directory and run `python -m pip wheel --no-deps .` with the [Windows build prerequisites](https://pymupdf.readthedocs.io/en/latest/installation.html). The sdist includes the build logic and uses the pinned MuPDF version. A custom wheel changes the candidate and needs a new provenance check. No local parser patch is required. Corresponding source must support rebuilding and modifying the covered code. Byte-identical compiler output is a separate reproducibility goal.
- For production hosting set RAG_PDF_SOURCE_TAG and RAG_PDF_SOURCE_SHA only after validating the source asset for that stable tag against BUILD.json and the deployed revision. The production Vercel build checks the commit against VERCEL_GIT_COMMIT_SHA. Both interface links then target the release source ZIP. Test unauthenticated access to the archive, including during disconnection. This has not been deployed.

## Decision on 21 December 2026

The owner elected [GNU AGPL version 3 only](../../LICENSE) for the combined project, retaining PyMuPDF and MuPDF. The [original MIT permission and copyright](../../LICENSE-MIT.txt) remain intact. MIT permits sublicensing subject to notice retention. The license was present from the initial commit. History through 00eca80 includes work by Pranathi38 and Shinnosukedesu in notebooks, experiments and dependency changes (507f32c, b485c4d and 6713317). Those earlier contributions retain their MIT terms. No copyright assignment is inferred. Existing releases retain their original grants. No institutional assignment agreement was identified in the checkout. Ask whether a separate signed assignment or restricted third-party data grant exists. Do not infer institutional ownership from student status. [MIT terms](https://opensource.org/license/mit) · [AGPL text](https://spdx.org/licenses/AGPL-3.0-only.html) · [Artifex](https://artifex.com/licensing/).

| Distribution | Decision |
|---|---|
| Private development | Local evaluation can continue. No paid license selected. |
| Public repository | Combined application under AGPL-3.0-only. Preserve MIT, OFL and upstream notices. Review historical materials before pushing. |
| Windows | Qualify the installer with the current system VC++ prerequisite. Keep the exact matching source and notices accessible. Treat the PDF engine as covered despite isolation. |
| Android | Independent native build. No PyMuPDF wheel. PDFium and wrapper notices included. Sign and test production bytes separately. |
| Hosted web | Do not deploy until the exact reviewed source is accessible for that deployment. Preserve legal notices in distributed JavaScript. Pairing authorizes a local engine. |

### Corresponding source

For each reviewed commit, build both platforms and run [source_bundle.py](../../scripts/source_bundle.py) against the asset directory. It archives the committed tree, including interface definitions, configuration, tests, packaging and installation scripts, and adds checked PyMuPDF 1.28.2, MuPDF 1.28.2 and certifi source archives. The PyMuPDF build script names that MuPDF archive. No parser patch is applied. Windows excludes the PyMuPDF CLI and generated command shims. The source archive includes the original upstream sources and the exclusion script. BUILD.json records the Git revision, download locations and SHA-256 values. This process does not export the working directory, personal databases or signing material.

Section 6(d) distribution should keep matching machine-readable sources available alongside the binaries without an extra charge. The draft workflow also produces notices and SHA-256 sums. Check out that commit on a clean machine, verify the archives, rebuild from the included scripts and audit all non-system dependencies and required installation information. Add any further required covered sources and rebuild instructions before clearance. Validate the section 5 modification notices and dates. Assess section 6 User Product installation obligations for the actual channel. Never publish production signing keys.

For network use, Settings and the disconnected screen link to the repository source instructions. Before deploying a modified covered version, make an exact matching archive available at the referenced destination for all remote users, including section 13 users. Use an immutable link for a hosted build whose revision differs from the release. Test with a signed-out browser. A moving branch or a local-only archive cannot serve as the public offer. Retain previous source alongside each corresponding release.

## Package evidence

The Windows build verifies the embedded Python and WebView2 archives against pinned SHA-256 values. [The inventory check](../../desktop/inventory.py) compares installed wheels and selected npm packages to the pins and lock, checks notice presence, rejects unexpected private file types and emits notices/inventory.json. Recompute every notice hash from the actual compressed members. These are component notices, not a full binary provenance attestation. Review changes to build scripts, native DLLs, transitive libraries and bundler output every release.

| Shipped component | License evidence and required follow-up |
|---|---|
| RAG-PDF | Root AGPL and historical MIT notices accompany the binaries. |
| CPython 3.13.17 embedded x64 | runtime/LICENSE.txt and [Python notices](https://docs.python.org/3/license.html). Preserve bundled third-party licenses. Supplemental [build dependency notices](../../desktop/notices/CPython-dependencies.txt) cover OpenSSL, SQLite, Expat, libffi and compression. vcruntime140.dll and vcruntime140_1.dll arrive in the official embed ZIP. The [Microsoft redistribution list](https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution) is conditional on the applicable license. The embedded archive is a build input. Both files are excluded from the Windows packages. See the system dependency below. |
| PyMuPDF 1.28.2 | Dual license as above. Wheel COPYING retained. The portable build excludes the CLI affected by [CVE-2026-82035](https://github.com/advisories/GHSA-434w-92hw-f2m3). Keep a dated packaging statement and include the source and build recipe when satisfying applicable source obligations. Full dependency text from [SPDX](https://github.com/spdx/license-list-data/blob/main/text/AGPL-3.0-only.txt) added to notices. See the source comparison above. |
| NumPy 2.2.6 | BSD-3-Clause. Keep the entire wheel license including LAPACK, OpenBLAS, Zlib, MIT and GCC runtime exception material. The [staging script](../../desktop/system_runtime.py) removes the renamed Microsoft DLL and restores the MSVCP140.dll system dependency of two hash-pinned unsigned extensions. It updates their PE checksums and wheel RECORD. NumPy source and license terms are unchanged. |
| onnxruntime and onnxruntime-android 1.23.2 | MIT and ThirdPartyNotices.txt in the Python package and Android assets. Preserve all included notices. Check the [runtime project](https://github.com/microsoft/onnxruntime/tree/v1.23.2) and exact native libraries when upgrading. Windows only installs the inference subset of dependencies. Training and conversion tools are outside the qualified path. |
| starlette 1.7.0, uvicorn 0.54.0, httpx 0.28.1, httpcore 1.0.9, idna 3.20, click 8.5.1, colorama 0.4.6 | BSD family. Keep each distribution's notice, conditions and disclaimer. |
| anyio 4.16.0, h11 0.16.0, exceptiongroup 1.3.2, sniffio 1.3.1, typing_extensions 4.16.0 | MIT for the first three, MIT or Apache-2.0 for sniffio, PSF-2.0 for typing_extensions. Wheel notices retained. |
| certifi 2026.11.20 | MPL-2.0. The CA bundle is public certificate material. Preserve the notice, provide recipients the [matching source](https://pypi.org/project/certifi/2026.11.20/#files) and archive an exact source snapshot for release. See [Mozilla guidance](https://www.mozilla.org/en-US/MPL/2.0/FAQ/). |
| WebView2 SDK 1.0.4402.50 | Loader and managed DLLs use the supplied redistribution terms. Both LICENSE and NOTICE included. [Evergreen Runtime](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution) stays a system prerequisite. No fixed runtime or bootstrapper redistributed. |
| react and react-dom 19.3.1, react-router and react-router-dom 7.18.5, scheduler 0.28.0, cookie 1.1.1, set-cookie-parser 2.7.3 | MIT. Copied package licenses. The lock includes build and optional platform packages outside the browser runtime. Verify final bundle composition before public hosting. |
| pdfjs-dist 6.5.438 | Apache-2.0. License included. Check bundled worker and third-party notices for each build. No separate WASM, standard-font packs or Node canvas native library observed in the Windows frontend output. |
| IBM Plex Mono, Instrument Sans, Newsreader | OFL texts alongside fonts in frontend/dist/fonts. Keep authorship and reserved-name conditions on modification. |

The static build now emits THIRD-PARTY.txt from the modules Vite includes. Verify its delivery and all font notices on the selected host before deploying. Build tooling, tests, development SDKs, historical research dependencies, the evaluation paper and NASA fixtures are outside the distributed app. Keep these separate. A full legal clearance for historical assets, marks, all transitive native code and fonts is outstanding.

### Microsoft runtime on Windows

[Microsoft's VC++ terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files?view=msvc-170) limit binary redistribution to licensed Visual Studio users under the relevant agreement. The [CPython embedded ZIP](https://docs.python.org/3.13/using/windows.html#the-embeddable-package) includes Microsoft DLLs. We found no separate downstream grant that we can rely on for bundling them here. The Windows packages now rely on Microsoft's [system-installed x64 v14 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist?view=msvc-170) at least 14.51.36247, the version observed in the pinned CPython archive. Users obtain it directly from Microsoft if absent. No Microsoft runtime installer is bundled or invoked.

The pefile 2024.8.26 wheel is a hash-verified build tool only. The packaging step checks the embedded Python, ONNX Runtime, PyMuPDF and NumPy including FFT, and verifies all three loaded runtime paths point to System32. The archive checker rejects local VC runtime DLLs and checks both updated NumPy extension hashes. For an upgrade from an evaluation build containing older private runtime DLLs, extract to a new directory or uninstall the old program first after backing up the user profile. Do not combine old and new application files.

### Android runtime graph

The resolved debugRuntimeClasspath contains ONNX Runtime Android 1.23.2 (MIT plus upstream ThirdPartyNotices), PdfiumAndroid, core and API 2.0.3 (Apache-2.0 wrapper with separately licensed PDFium), Kotlin stdlib 2.4.10, JetBrains annotations 23.0.0 and kotlinx-coroutines Android/core JVM 1.10.2 (Apache-2.0). The BOM controls versions. JUnit, Gradle, AGP, JDK and the SDK are build or test inputs. APK native libraries include libonnxruntime, libonnxruntime4j_jni, libpdfium and libpdfiumandroid. Keep the release graph aligned with the debug inventory and retain the Apache license and each applicable upstream NOTICE. System PdfRenderer remains part of Android.

## Optional models

No MiniLM or BGE weights are bundled. The pinned Windows ONNX Runtime wheel includes three example graphs totaling 903 bytes. The package verifier checks their exact hashes. MiniLM uses an [Apache-2.0 upstream model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) and [Xenova conversion](https://huggingface.co/Xenova/all-MiniLM-L6-v2). BGE uses [MIT upstream weights](https://huggingface.co/BAAI/bge-small-en-v1.5) and a [separate conversion](https://huggingface.co/Xenova/bge-small-en-v1.5). Hashes, revisions and tokenizer parameters are in [compact.py](../../backend/product/compact.py). Before bundling or mirroring, review the precise revision of each conversion, vocabulary and derived files, document modifications and supply applicable licenses and notices. Do not infer a right to redistribute an arbitrary Ollama model from the runtime license. Each model and each cloud service has its own terms.
