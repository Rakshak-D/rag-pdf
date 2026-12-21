# RAG-PDF redistribution review

## Decision on 21 December 2026

The owner elected [GNU AGPL version 3 only](../../LICENSE) for the combined project, retaining PyMuPDF and MuPDF. The [original MIT permission and copyright](../../LICENSE-MIT.txt) remain intact. MIT permits sublicensing subject to notice retention. The license was present from the initial commit. History through 00eca80 includes work by Pranathi38 and Shinnosukedesu in notebooks, experiments and dependency changes (507f32c, b485c4d and 6713317). Those earlier contributions retain their MIT terms. No copyright assignment is inferred. Existing releases retain their original grants. Check university rights, contributor authority and any third-party notebook inputs before making ownership representations. [MIT terms](https://opensource.org/license/mit) · [AGPL text](https://spdx.org/licenses/AGPL-3.0-only.html) · [Artifex](https://artifex.com/licensing/).

| Distribution | Decision |
|---|---|
| Private development | Local evaluation can continue. No paid license selected. |
| Public repository | Combined application under AGPL-3.0-only. Preserve MIT, OFL and upstream notices. Review historical materials before pushing. |
| Windows | Hold public downloads for native provenance, WebView2 redistribution compatibility, install and corresponding-source rebuild checks. Treat the PDF engine as covered despite isolation. |
| Android | Independent native build. No PyMuPDF wheel. Verify PDFium transitive notices and release signing separately. |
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
| CPython 3.13.17 embedded x64 | runtime/LICENSE.txt and [Python notices](https://docs.python.org/3/license.html). Preserve bundled third-party licenses. Reconcile OpenSSL, SQLite, libffi, compression and VC runtime redistribution with this exact Windows embed build before wider distribution. |
| PyMuPDF 1.28.2 | Dual license as above. Wheel COPYING retained. The portable build excludes the CLI affected by [CVE-2026-82035](https://github.com/advisories/GHSA-434w-92hw-f2m3). Keep a dated packaging statement and include the source and build recipe when satisfying applicable source obligations. Full dependency text from [SPDX](https://github.com/spdx/license-list-data/blob/main/text/AGPL-3.0-only.txt) added to notices. Confirm source and the native MuPDF dependency inventory before shipment. |
| NumPy 2.2.6 | BSD-3-Clause. Keep the entire wheel license including LAPACK, OpenBLAS, Zlib, MIT and GCC runtime exception material. Confirm the exception for the delivered binaries. |
| onnxruntime and onnxruntime-android 1.23.2 | MIT and ThirdPartyNotices.txt in the Python package and Android assets. Preserve all included notices. Check the [runtime project](https://github.com/microsoft/onnxruntime/tree/v1.23.2) and exact native libraries when upgrading. Windows only installs the inference subset of dependencies. Training and conversion tools are outside the qualified path. |
| starlette 1.7.0, uvicorn 0.54.0, httpx 0.28.1, httpcore 1.0.9, idna 3.20, click 8.5.1, colorama 0.4.6 | BSD family. Keep each distribution's notice, conditions and disclaimer. |
| anyio 4.16.0, h11 0.16.0, exceptiongroup 1.3.2, sniffio 1.3.1, typing_extensions 4.16.0 | MIT for the first three, MIT or Apache-2.0 for sniffio, PSF-2.0 for typing_extensions. Wheel notices retained. |
| certifi 2026.11.20 | MPL-2.0. The CA bundle is public certificate material. Preserve the notice, provide recipients the [matching source](https://pypi.org/project/certifi/2026.11.20/#files) and archive an exact source snapshot for release. See [Mozilla guidance](https://www.mozilla.org/en-US/MPL/2.0/FAQ/). |
| WebView2 SDK 1.0.4402.50 | Loader and managed DLLs use the supplied redistribution terms. Both LICENSE and NOTICE included. [Evergreen Runtime](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution) stays a system prerequisite. No fixed runtime or bootstrapper redistributed. |
| react and react-dom 19.3.1, react-router and react-router-dom 7.18.5, scheduler 0.28.0, cookie 1.1.1, set-cookie-parser 2.7.3 | MIT. Copied package licenses. The lock includes build and optional platform packages outside the browser runtime. Verify final bundle composition before public hosting. |
| pdfjs-dist 6.5.438 | Apache-2.0. License included. Check bundled worker and third-party notices for each build. No separate WASM, standard-font packs or Node canvas native library observed in the Windows frontend output. |
| IBM Plex Mono, Instrument Sans, Newsreader | OFL texts alongside fonts in frontend/dist/fonts. Keep authorship and reserved-name conditions on modification. |

The static build now emits THIRD-PARTY.txt from the modules Vite includes. Verify its delivery and all font notices on the selected host before deploying. Build tooling, tests, development SDKs, historical research dependencies, the evaluation paper and NASA fixtures are outside the distributed app. Keep these separate. A full legal clearance for historical assets, marks, all transitive native code and fonts is outstanding.

### Android runtime graph

The resolved debugRuntimeClasspath contains ONNX Runtime Android 1.23.2 (MIT plus upstream ThirdPartyNotices), PdfiumAndroid, core and API 2.0.3 (Apache-2.0 wrapper with separately licensed PDFium), Kotlin stdlib 2.4.10, JetBrains annotations 23.0.0 and kotlinx-coroutines Android/core JVM 1.10.2 (Apache-2.0). The BOM controls versions. JUnit, Gradle, AGP, JDK and the SDK are build or test inputs. APK native libraries include libonnxruntime, libonnxruntime4j_jni, libpdfium and libpdfiumandroid. Verify PDFium's precise upstream revision, nested notices and native source availability with the wrapper maintainer. Compare the release graph with the debug inventory and retain the Apache license and each applicable upstream NOTICE. System PdfRenderer remains part of Android.

## Optional models

No MiniLM or BGE weights are bundled. The pinned Windows ONNX Runtime wheel includes three example graphs totaling 903 bytes. The package verifier checks their exact hashes. MiniLM uses an [Apache-2.0 upstream model](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) and [Xenova conversion](https://huggingface.co/Xenova/all-MiniLM-L6-v2). BGE uses [MIT upstream weights](https://huggingface.co/BAAI/bge-small-en-v1.5) and a [separate conversion](https://huggingface.co/Xenova/bge-small-en-v1.5). Hashes, revisions and tokenizer parameters are in [compact.py](../../backend/product/compact.py). Before bundling or mirroring, review the precise revision of each conversion, vocabulary and derived files, document modifications and supply applicable licenses and notices. Do not infer a right to redistribute an arbitrary Ollama model from the runtime license. Each model and each cloud service has its own terms.
