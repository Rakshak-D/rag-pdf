# Preparing a RAG-PDF release

The observed remote tag is v1.1.0-beta.1. Reserve v1.1.0 for the first approved stable build if it remains unused. Internal Android code 11 supersedes code 10. Never overwrite a tag or reuse a production version code.

## Reproduce from a clean checkout

- Follow [the README](../../README.md) and use Node 24. For Windows x64 install .NET Framework 4.8, WebView2 and the pinned Inno Setup compiler from [native.yml](../../.github/workflows/native.yml). With the activated Python environment, run `./desktop/build.ps1 -Smoke` on an isolated Windows host and `./desktop/build.ps1 -InstallerCompiler <absolute-path-to-ISCC.exe>`. Run `python -m scripts.desktop_probe <extracted-portable-folder>` with port 5197 free. For a fresh build the script fetches and checks CPython and the WebView2 SDK and installs the pinned wheels. The packaging path does not require the developer's cached runtime.
- Use JDK 21, Gradle 9.9.4, Android platform 37.2 and build tools 37.0.0. Set ANDROID_HOME, JAVA_HOME and PYTHON to the SDK, JDK and Python executable. Run `gradle -p android -PtargetAbi=x86_64 assembleDebug assembleDebugAndroidTest testDebugUnitTest lintDebug` then `gradle -p android -PtargetAbi=arm64-v8a assembleDebug`. See the workflow for disposable Android 14 and 15 checks. Release variants use assembleRelease. Use the exact tool versions and inspect Gradle's releaseRuntimeClasspath and the generated native dependencies.
- Verify each binary with [the distribution checker](../../scripts/verify_distribution.py) where supported. Inspect the installer separately. Run `python scripts/source_bundle.py downloads` from a clean committed revision. Check the resulting two archives and the [licensing gates](redistribution.md). The source snapshot includes approved Git content only. Inspect the exact tree and history for secrets before sharing.

## Signing and release authority

Only after owner authorization, generate a dedicated Android signing identity on an offline owner-controlled system. Use an empty private directory outside this repository. Run the following command interactively. Enter credentials only at the password prompts.

```text
keytool -genkeypair -storetype JKS -keystore rag-pdf-release.jks -alias rag-pdf -keyalg RSA -keysize 4096 -validity 10000
keytool -list -v -keystore rag-pdf-release.jks -alias rag-pdf
```

Choose unique long random store and key passwords in a password manager. Keep two encrypted offline copies in separate places. Restore a copy on a separate offline host, sign a test APK and compare the certificate SHA-256 against the recorded fingerprint. The same key is needed for upgrades. Never paste a key into a terminal command, commit a keystore or put credentials in project properties. Use the protected release environment secret UI or a secure secret manager. Base64 encoding is not encryption.

The native workflow uses ANDROID_KEYSTORE_BASE64, ANDROID_STORE_PASSWORD, ANDROID_KEY_PASSWORD and ANDROID_KEY_ALIAS. Set ANDROID_CERT_SHA256 to the lower-case hexadecimal certificate digest without separators. Use a protected environment with required human approval and protected stable tags. Restrict who can change the workflow. Set CLEARED_RELEASE_SHA only for an exact reviewed commit after testing source access, installer, signatures, upgrade, physical devices and privacy. The manual action prepares a draft only. Keep publication separate. Pull request CI has read-only repository access and no signing credentials. Check available Actions minutes and storage before enabling recurring private builds.

Verify the signed APK with `apksigner verify --verbose --print-certs`, `zipalign -c -P 16 4` and the ELF check. Install the prior signed APK on a test device, populate synthetic data and use adb install -r with the candidate. Confirm history, drafts, notes, settings, PDF positions and provider slots. A debug installation uses app.ragpdf.debug and stays separate from app.ragpdf. Follow [the backup guide](local-storage.md). Never uninstall as a signature workaround.

Android signing itself needs no purchased certificate. [Google's current verification program](https://developer.android.com/developer-verification/guides) lists regional enforcement from 30 September 2026 for certified devices in Brazil, Indonesia, Singapore and Thailand and later expansion. A GitHub download is still subject to the device's installation rules. Full distribution involves identity and package registration. Limited distribution is intended for up to 20 devices by invitation. Unregistered apps may require the system's advanced flow. Check region and account requirements before promising general availability. [Android app signing](https://developer.android.com/studio/publish/app-signing).

## Windows

The EXE files are unsigned. Verify hashes against an authenticated release and keep Windows protection enabled. Use a disposable Windows account or VM for the first install, restart, Unicode and spaced paths, upgrades, uninstall and reinstall, including admin installation if offered. Preserve the profile. The installer uses Inno Setup 6.4.3 by Jordan Russell and Martijn Laan. Retain copyright and site notices. Check the bundled license and [current commercial terms](https://jrsoftware.org/inno-setup/purchase) before changing tool versions or use.

[SignPath Foundation conditions](https://signpath.org/terms) require an actively maintained, documented project already released in the requested form. Resolve the commercial dual-license and proprietary-component criteria with the Foundation, particularly Artifex and bundled WebView2 DLLs. Verify the System Library analysis. Do not assume eligibility. Prepare repository ownership, reviewed commits, CI provenance, maintainer and approver roles, MFA, a public privacy statement and their required attribution if accepted. Use an approved GitHub Actions connector and immutable artifacts only after onboarding. Sign the app executable before building setup, sign setup next, verify Authenticode and regenerate checksums. No signing service is active. [Microsoft Store distribution](https://learn.microsoft.com/en-us/windows/msix/package/signing-package-overview) could provide Store signing for a separately qualified MSIX. It does not sign the GitHub setup EXE.

## Privacy and offline generation

No analytics service is required. Documents, local indexes and conversations are kept in the selected profile. Provider discovery and configured cloud capabilities contact the chosen service. Questions, recent context, user preferences, source passages and selected images may leave the device. Whole-document and embedding operations can transmit substantially more. Downloads contact the model distributor. Hosted pairing loads scripts from the host, which sees ordinary web request metadata. Protect backups like the original documents. See [pairing and revocation](hosted.md).

Android local generation remains deferred. [LiteRT-LM](https://ai.google.dev/edge/litert-lm/android) is a candidate. Runtime and model licenses, tokenizer and conversion provenance, device compatibility, download and storage cost, RAM under concurrent PDF use, CPU/GPU fallback, token rate, cancellation, low-memory recovery and battery and thermal behavior require a selected model and physical testing. No weights were authorized for download. Local reading, search and cloze generation are independent of this decision.
