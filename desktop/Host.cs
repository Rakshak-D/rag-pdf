using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]
[assembly: System.Reflection.AssemblyProduct("RAG-PDF")]

class Host : Form {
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
            if (!first) return;
            Application.EnableVisualStyles();
            Application.Run(new Host());
        }
    }

    Host() {
        Text = "RAG-PDF";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Size = new Size(1240, 840);
        MinimumSize = new Size(400, 480);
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
            var elapsed = Stopwatch.StartNew();
#endif
            engine = Process.Start(info);
            var line = engine.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(line, Task.Delay(30000)) != line || String.IsNullOrEmpty(line.Result))
                throw new InvalidOperationException();
            if (closing) return;
            var token = line.Result;
            var profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                       "RAG-PDF", "WebView");
#if SMOKE
            profile = Path.Combine(sandbox, "WebView");
#endif
            var environment = await CoreWebView2Environment.CreateAsync(null, profile);
            await view.EnsureCoreWebView2Async(environment);
            if (closing) return;
            var web = view.CoreWebView2;
            web.Settings.AreHostObjectsAllowed = false;
            web.Settings.IsWebMessageEnabled = false;
            web.Settings.AreDevToolsEnabled = false;
            web.Settings.IsPasswordAutosaveEnabled = false;
            web.Settings.IsGeneralAutofillEnabled = false;
            web.NewWindowRequested += (s, e) => e.Handled = true;
            web.NavigationStarting += (s, e) => e.Cancel = !e.Uri.StartsWith(Origin, StringComparison.Ordinal);
            web.AddWebResourceRequestedFilter(Origin + "*", CoreWebView2WebResourceContext.All);
            web.WebResourceRequested += (s, e) => {
                if (e.Request.Uri.StartsWith(Origin, StringComparison.Ordinal))
                    e.Request.Headers.SetHeader("X-RAG-Desktop", token);
            };
            engine.Exited += (s, e) => {
                if (!closing && IsHandleCreated) BeginInvoke((Action)Close);
            };
            engine.EnableRaisingEvents = true;
#if SMOKE
            web.Navigate(Origin + "settings");
            for (int i = 0; i < 100; ++i) {
                await Task.Delay(100);
                if (await web.ExecuteScriptAsync("document.body.innerText.includes('Answer provider')") == "true") {
                    Console.WriteLine("Settings ms " + elapsed.ElapsedMilliseconds);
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
                        location.href='/library';
                    })()");
                    for (int j = 0; j < 150; ++j) {
                        await Task.Delay(100);
                        if (await web.ExecuteScriptAsync(
                            "document.querySelector('.doc-card[data-state=ready] a')?.click();" +
                            "!!document.querySelector('.pdf-page .textLayer span')") != "true") continue;
                        Console.WriteLine("Reader ms " + elapsed.ElapsedMilliseconds);
                        await Task.Delay(15000);
                        using (var capture = File.Create(Path.Combine(sandbox, "reader.png")))
                            await web.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, capture);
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
        } catch {
            if (closing) return;
#if SMOKE
            Environment.ExitCode = 1;
#else
            MessageBox.Show("Could not start RAG-PDF. Check WebView2 and whether port 5197 is in use.");
#endif
            Close();
        }
    }

    async void Stop(object sender, FormClosingEventArgs e) {
        if (engine == null || engine.HasExited) return;
        e.Cancel = true;
        if (closing) return;
        closing = true;
        view.Dispose();
        engine.StandardInput.Close();
        await Task.Run(() => engine.WaitForExit());
        engine.Dispose();
        engine = null;
        Close();
    }
}
