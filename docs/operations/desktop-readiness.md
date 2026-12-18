# Windows desktop readiness

The [optional hosted interface](hosted.md) runs in a browser tab. Use the local launcher for offline reading and desktop installation.

The supported local entry point is a loopback web application. The [experimental Windows bundle](qualification.md) uses a WebView2 host and embedded CPython. Its launcher starts one Starlette server and serves the existing React and PDF.js interface. Ollama runs separately. An installed Edge site window can give the browser interface a standalone window while the Python launcher remains responsible for the server.

## Native host options

- **pywebview with Edge Chromium** is the smallest native prototype. Reuse the installed WebView2 Runtime, wait for the authorized loopback server to become healthy, and open that origin in a window titled RAG-PDF. A production host would need to own the listener and profile, block unwanted navigation, and test downloads, clipboard permissions, file dialogs and drag-and-drop on Windows. Keep Python methods and filesystem access out of the JavaScript bridge. [pywebview engine and runtime](https://pywebview.flowrl.com/guide/web_engine.html) · [Microsoft WebView2 navigation and distribution](https://learn.microsoft.com/en-us/windows/apps/develop/ui/controls/webview2)
- **Tauri 2** uses WebView2 on Windows and can bundle an external executable. Each target needs a packaged Python sidecar and explicit capabilities. This introduces a Rust build and installer pipeline alongside the existing Python app. [Tauri sidecar guide](https://v2.tauri.app/develop/sidecar/) · [Tauri Windows installers](https://v2.tauri.app/distribute/windows-installer/)

## Packaging boundary

The Windows PDF sandbox launches the base Python interpreter against a worker script using a restricted process and a job object. In a frozen app, the executable and worker resource layout change. Qualification requires a bundled worker entry point that still receives the restricted token and job limits, plus tests for cancellation and process cleanup. Keep the lightweight dependencies in `requirements.txt` as the packaging base. The research stack, model weights and user state belong outside an installer.

## Prototype result

A Windows test with pywebview 6.2.1 and the installed WebView2 Runtime opened RAG-PDF in a native window. It displayed the PDF.js text layer from a synthetic fixture, exposed the standard clipboard API, refused a second listener on the same port, and stopped its owned backend gracefully while Ollama stayed online. These checks use disposable state.

Browser mode remains the supported route. Native file pickers, drag-and-drop, clipboard permissions and exports need dedicated Windows tests. The new host has separate smoke checks. No native launcher, executable or installer has been published.
