using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]
[assembly: System.Reflection.AssemblyFileVersion("1.1.0.0")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]
[assembly: System.Reflection.AssemblyProduct("RAG-PDF")]

class Host : Form {
    // Use the same per-process profile as the embedded engine, including in
    // an isolated evaluation account. Never mix WebView data between profiles.
    static readonly string LocalData = Environment.GetEnvironmentVariable("LOCALAPPDATA")
        ?? Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
    const string Origin = "http://127.0.0.1:5197/";
    readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };
    Process engine;
    bool closing;

    [STAThread]
    static void Main() {
        foreach (string key in Environment.GetEnvironmentVariables().Keys)
            if (key.EndsWith("_API_KEY", StringComparison.OrdinalIgnoreCase) ||
                key.EndsWith("_SECRET", StringComparison.OrdinalIgnoreCase) ||
                key.EndsWith("_TOKEN", StringComparison.OrdinalIgnoreCase))
                Environment.SetEnvironmentVariable(key, null);
        bool first;
        using (var gate = new Mutex(true, @"Local\RAG-PDF.Desktop", out first)) {
            if (!first) {
#if SMOKE
                Console.Error.WriteLine("Close the existing RAG-PDF instance before the isolated smoke run.");
                Environment.ExitCode = 1;
#endif
                return;
            }
            Application.EnableVisualStyles();
            foreach (string dll in new[] { "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll" }) {
                string path = Path.Combine(Environment.SystemDirectory, dll);
                if (File.Exists(path)) {
                    var file = FileVersionInfo.GetVersionInfo(path);
                    var installed = new Version(file.FileMajorPart, file.FileMinorPart, file.FileBuildPart);
                    if (installed >= new Version(14, 51, 36247)) continue;
                }
#if SMOKE
                Console.Error.WriteLine("Missing current x64 VC++ Redistributable");
                Environment.ExitCode = 1;
#else
                MessageBox.Show("Install or update the Microsoft Visual C++ v14 x64 Redistributable " +
                    "from https://aka.ms/vc14/vc_redist.x64.exe and reopen RAG-PDF.", "RAG-PDF",
                    MessageBoxButtons.OK, MessageBoxIcon.Information);
#endif
                return;
            }
            Application.Run(new Host());
        }
    }

    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);
    [DllImport("user32.dll")]
    static extern uint GetDpiForWindow(IntPtr hwnd);

#if SMOKE
    [DllImport("user32.dll")]
    static extern bool PrintWindow(IntPtr window, IntPtr target, uint flags);
    [DllImport("user32.dll")]
    static extern IntPtr GetWindowDpiAwarenessContext(IntPtr window);
    [DllImport("user32.dll")]
    static extern bool AreDpiAwarenessContextsEqual(IntPtr left, IntPtr right);
    static void TraceSmoke(string line) {
        File.AppendAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "smoke.log"),
                           DateTime.UtcNow.ToString("O") + " " + line + Environment.NewLine);
    }
    void CaptureFrame(string path) {
        if (!AreDpiAwarenessContextsEqual(GetWindowDpiAwarenessContext(Handle), new IntPtr(-4)))
            throw new InvalidOperationException("Per-monitor v2 awareness missing");
        using (var image = new Bitmap(Width, Height, System.Drawing.Imaging.PixelFormat.Format24bppRgb)) {
            using (var canvas = Graphics.FromImage(image)) {
                var dc = canvas.GetHdc();
                try { if (!PrintWindow(Handle, dc, 2)) throw new InvalidOperationException("Window capture failed"); }
                finally { canvas.ReleaseHdc(dc); }
            }
            image.Save(path, System.Drawing.Imaging.ImageFormat.Png);
        }
    }
#endif

    // Only accept a pair of opaque CSS hex colours from our own top-level document.
    const string ThemeObserver = @"if (self === top && location.origin + '/' === '" + Origin + @"') {
        addEventListener('DOMContentLoaded', () => {
            const root = document.documentElement;
            function sync() {
                const css = getComputedStyle(root);
                const color = key => css.getPropertyValue(key).trim();
                chrome.webview.postMessage(color('--desk') + ',' + color('--ink'));
            }
            new MutationObserver(sync).observe(root, {attributes:true, attributeFilter:['data-theme']});
            matchMedia('(prefers-color-scheme: dark)').addEventListener('change', sync);
            sync();
        });
    }";
    string palette;
    readonly string paletteFile = Path.Combine(LocalData,
                                                "RAG-PDF", "frame.txt");

    void ApplyPalette(string value) {
        if (String.IsNullOrEmpty(value) || !System.Text.RegularExpressions.Regex.IsMatch(value,
                @"\A#[0-9a-fA-F]{6},#[0-9a-fA-F]{6}\z")) return;
        palette = value;
        bool contrast = SystemInformation.HighContrast;
        Color desk = contrast ? SystemColors.Window : ColorTranslator.FromHtml(value.Substring(0,7));
        BackColor = desk;
        view.DefaultBackgroundColor = desk;
        if (!IsHandleCreated) return;
        int dark = !contrast && desk.GetBrightness() < 0.5f ? 1 : 0;
        int background = contrast ? -1 : ColorTranslator.ToWin32(desk);
        int ink = contrast ? -1 : ColorTranslator.ToWin32(ColorTranslator.FromHtml(value.Substring(8)));
        // Older DWM versions ignore unsupported attributes. Keep the OS-owned frame.
        DwmSetWindowAttribute(Handle, 20, ref dark, 4);
        DwmSetWindowAttribute(Handle, 35, ref background, 4);
        DwmSetWindowAttribute(Handle, 36, ref ink, 4);
    }

    Host() {
        Text = "RAG-PDF";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        bool dark = Object.Equals(0, Registry.GetValue(
            @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1));
        ApplyPalette(dark ? "#0b0b0d,#ededf0" : "#e7e5df,#18181b");
#if !SMOKE
        try { if (File.Exists(paletteFile)) ApplyPalette(File.ReadAllText(paletteFile)); }
        catch (IOException) {} catch (UnauthorizedAccessException) {}
#endif
        HandleCreated += (s,e) => ApplyPalette(palette);
        SystemColorsChanged += (s,e) => ApplyPalette(palette);
        StartPosition = FormStartPosition.CenterScreen;
        Load += (s,e) => {
            double scale = GetDpiForWindow(Handle) / 96.0;
            var area = Screen.FromHandle(Handle).WorkingArea;
            MinimumSize = new Size((int)(360 * scale), (int)(400 * scale));
            Size = new Size(Math.Min(area.Width, (int)(1240 * scale)), Math.Min(area.Height, (int)(840 * scale)));
            CenterToScreen();
        };
        Controls.Add(view);
        Shown += Start;
        FormClosing += Stop;
    }

    async void Start(object sender, EventArgs args) {
        var folder = AppDomain.CurrentDomain.BaseDirectory;
        try {
            var info = new ProcessStartInfo(Path.Combine(folder, @"runtime\python.exe"), "-B engine.py") {
                WorkingDirectory = folder, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true
            };
#if SMOKE
            var sandbox = Path.Combine(folder, "smoke-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(sandbox);
            info.EnvironmentVariables["LOCALAPPDATA"] = sandbox;
            Environment.ExitCode = 1;
            TraceSmoke("Starting isolated engine");
            var elapsed = Stopwatch.StartNew();
#endif
            string profileName = "Original";
#if !SMOKE
            var marker = Path.Combine(LocalData, "RAG-PDF", "next-profile");
            if (File.Exists(marker)) {
                var requested = File.ReadAllText(marker);
                if (System.Text.RegularExpressions.Regex.IsMatch(requested, @"\ARestore-[0-9a-f]{12}\z") &&
                    File.Exists(Path.Combine(LocalData, "RAG-PDF", requested, "State", "rag-pdf.sqlite3")))
                    profileName = requested;
            }
#endif
            info.EnvironmentVariables["RAG_PROFILE"] = profileName;
            engine = Process.Start(info);
            var line = engine.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(line, Task.Delay(30000)) != line || String.IsNullOrEmpty(line.Result))
                throw new InvalidOperationException();
            if (closing) return;
            var token = line.Result;
            var profile = Path.Combine(LocalData,
                                       "RAG-PDF", profileName == "Original" ? "" : profileName, "WebView");
#if SMOKE
            profile = Path.Combine(sandbox, "WebView");
#endif
#if SMOKE
            TraceSmoke("Creating isolated WebView");
#endif
            var environment = await CoreWebView2Environment.CreateAsync(null, profile);
            await view.EnsureCoreWebView2Async(environment);
            if (closing) return;
            var web = view.CoreWebView2;
            web.Settings.AreHostObjectsAllowed = false;
            web.Settings.IsStatusBarEnabled = false;
            web.ContextMenuRequested += (s,e) => {
                // Preserve native editing shortcuts and selection actions, including accessibility.
                var menu = e.MenuItems;
                for (int i = menu.Count - 1; i >= 0; --i) {
                    switch (menu[i].Name) {
                        case "cut": case "copy": case "paste": case "selectAll": case "undo": case "redo": break;
                        default: menu.RemoveAt(i); break;
                    }
                }
                if (menu.Count == 0) e.Handled = true;
            };
            web.WebMessageReceived += (s,e) => {
                if (!e.Source.StartsWith(Origin, StringComparison.Ordinal)) return;
                string value = e.WebMessageAsJson;
                if (value.Length == 17) ApplyPalette(value.Substring(1,15));
            };
            await web.AddScriptToExecuteOnDocumentCreatedAsync(ThemeObserver);
            web.Settings.AreDevToolsEnabled = false;
            web.Settings.IsPasswordAutosaveEnabled = false;
            web.Settings.IsGeneralAutofillEnabled = false;
            web.NewWindowRequested += (s, e) => {
                e.Handled = true;
                Uri url;
                if (!e.IsUserInitiated || !Uri.TryCreate(e.Uri, UriKind.Absolute, out url)
                    || url.Scheme != Uri.UriSchemeHttps || url.IsLoopback || url.UserInfo.Length != 0) return;
                try { Process.Start(new ProcessStartInfo(url.AbsoluteUri) { UseShellExecute = true }); }
                catch (System.ComponentModel.Win32Exception) { MessageBox.Show("Could not open the default browser."); }
            };
            web.NavigationStarting += (s, e) => e.Cancel = !e.Uri.StartsWith(Origin, StringComparison.Ordinal);
            web.AddWebResourceRequestedFilter(Origin + "*", CoreWebView2WebResourceContext.All);
            web.WebResourceRequested += (s, e) => {
                if (e.Request.Uri.StartsWith(Origin, StringComparison.Ordinal))
                    e.Request.Headers.SetHeader("X-RAG-Desktop", token);
            };
            engine.Exited += (s, e) => {
                if (!closing && IsHandleCreated) {
#if SMOKE
                    TraceSmoke("Unexpected engine exit " + engine.ExitCode);
#endif
                    BeginInvoke((Action)Close);
                }
            };
            engine.EnableRaisingEvents = true;
#if SMOKE
            TraceSmoke("Opening Settings");
            web.Navigate(Origin + "settings");
            for (int i = 0; i < 100; ++i) {
                await Task.Delay(100);
                if (await web.ExecuteScriptAsync("document.body.innerText.includes('Answer provider')") == "true") {
                    Console.WriteLine("Settings ms " + elapsed.ElapsedMilliseconds);
                    await web.ExecuteScriptAsync("document.documentElement.dataset.theme='dark'");
                    await Task.Delay(600);
                    Console.WriteLine("Window DPI " + GetDpiForWindow(Handle) + " DPR " +
                        await web.ExecuteScriptAsync("devicePixelRatio") + " frame " + palette);
                    if (BackColor.GetBrightness() > 0.5f || web.Settings.IsStatusBarEnabled)
                        throw new InvalidOperationException("Window theme or status bar");
                    CaptureFrame(Path.Combine(sandbox, "frame.png"));
                    using (var capture = File.Create(Path.Combine(sandbox, "settings.png")))
                        await web.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, capture);
                    var pdf = Convert.ToBase64String(File.ReadAllBytes(Path.Combine(folder, "fixture.pdf")));
                    await web.ExecuteScriptAsync(@"void (async () => {
                        const headers = {'X-RAG-PDF':'1', 'Content-Type':'application/json'};
                        const settings = await fetch('/api/settings', {method:'PUT', headers,
                            body:JSON.stringify({keyword_only:true})});
                        if (!settings.ok) return;
                        const data = Uint8Array.from(atob('" + pdf + @"'), c=>c.charCodeAt(0));
                        const upload = await fetch('/api/documents', {method:'POST', body:data,
                            headers:{'X-RAG-PDF':'1','Content-Type':'application/pdf','X-Filename':'Orbit.pdf'}});
                        if (!upload.ok) return;
                        localStorage.setItem('rag-pdf.theme','light');
                        location.href='/library';
                    })()");
                    for (int j = 0; j < 150; ++j) {
                        await Task.Delay(100);
                        if (await web.ExecuteScriptAsync(
                            "document.querySelector('.doc-card[data-state=ready] a')?.click();" +
                            "!!document.querySelector('.pdf-page .textLayer span')") != "true") continue;
                        Console.WriteLine("Reader ms " + elapsed.ElapsedMilliseconds);
                        await Task.Delay(1200);
                        if (BackColor.GetBrightness() < 0.5f)
                            throw new InvalidOperationException("System theme did not restore");
                        using (var capture = File.Create(Path.Combine(sandbox, "reader.png")))
                            await web.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, capture);
                        Environment.ExitCode = 0;
                        Close();
                        return;
                    }
                    throw new InvalidOperationException();
                }
            }
            throw new InvalidOperationException();
#else
            web.Navigate(Origin);
#endif
        } catch (Exception error) {
            if (closing) return;
            Debug.WriteLine(error.GetType().Name);
#if SMOKE
            TraceSmoke(error.ToString());
            Console.Error.WriteLine(error);
            Environment.ExitCode = 1;
#else
            MessageBox.Show("Could not start RAG-PDF. Check WebView2 and whether port 5197 is in use.");
#endif
            Close();
        }
    }

    async void Stop(object sender, FormClosingEventArgs e) {
#if SMOKE
        TraceSmoke("Closing " + e.CloseReason + " result " + Environment.ExitCode);
#endif
        if (engine == null || engine.HasExited) return;
        e.Cancel = true;
        if (closing) return;
        closing = true;
#if !SMOKE
        try { File.WriteAllText(paletteFile, palette); }
        catch (IOException) {} catch (UnauthorizedAccessException) {}
#endif
        view.Dispose();
        engine.StandardInput.Close();
        await Task.Run(() => engine.WaitForExit());
        engine.Dispose();
        engine = null;
        Close();
    }
}
