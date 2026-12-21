param([switch]$Smoke, [switch]$KeepBuild, [string]$InstallerCompiler, [string]$RuntimeArchive, [string]$RuntimeSha256)
if ($Smoke -and $InstallerCompiler) { throw 'Build the installer from the portable payload only' }
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$cache = New-Item -Force -ItemType Directory .local-temp
if ($cache.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked build cache' }
$out = Join-Path $cache "windows-$(Get-Date -Format yyyyMMdd-HHmmss)-$([guid]::NewGuid().ToString('N'))"
if (Test-Path -LiteralPath $out) { throw 'Build directory exists' }
New-Item -ItemType Directory "$out/runtime","$out/backend","$out/frontend" | Out-Null
function Get-VerifiedArchive($name, $url, $hash) {
    $path = Join-Path $cache "$name.zip"
    if (!(Test-Path $path)) { Invoke-WebRequest $url -OutFile $path }
    if ((Get-FileHash $path).Hash -ne $hash) { throw "Invalid archive $name" }
}
Get-VerifiedArchive py https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip 9E35319BFFEDAB8B36AD44D8F377CB4F1733BCEC257A0B6D04D94F01486DDB38
Get-VerifiedArchive wv https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/microsoft.web.webview2.1.0.4402.50.nupkg CE932A5FC2E49A050839434EEC3D31F8FF0B7CB8E2FFCC79CB541B256F4B1F2B
Expand-Archive "$cache/py.zip" "$out/runtime"
# Microsoft VC++ is an installed prerequisite, never part of this payload.
Remove-Item -LiteralPath "$out/runtime/vcruntime140.dll","$out/runtime/vcruntime140_1.dll"
Expand-Archive "$cache/wv.zip" "$out-wv"
Set-Content "$out/runtime/python313._pth" -Encoding ascii -Value @('python313.zip','.','Lib/site-packages','..')
if ($RuntimeArchive) {
    # Reuse only pinned, previously verified runtime packages for an offline host rebuild.
    if (!$RuntimeSha256 -or (Get-FileHash -LiteralPath $RuntimeArchive).Hash -ne $RuntimeSha256) {
        throw 'Runtime archive hash mismatch'
    }
    python desktop/reuse_runtime.py $RuntimeArchive $out
    if ($LASTEXITCODE) { throw 'Cached runtime verification failed' }
} else {
    python -m pip install -r requirements.txt -r requirements/compact.txt --only-binary=:all: --no-deps --python-version 3.13 --no-compile --target "$out/runtime/Lib/site-packages"
    if ($LASTEXITCODE) { throw 'Runtime install failed' }
    Get-VerifiedArchive pefile https://files.pythonhosted.org/packages/54/16/12b82f791c7f50ddec566873d5bdd245baa1491bac11d15ffb98aecc8f8b/pefile-2024.8.26-py3-none-any.whl 76f8b485dcd3b1bb8166f1128d395fa3d87af26360c2358fb75b80019b957c6f
    python -B desktop/system_runtime.py "$out/runtime" "$cache/pefile.zip"
    if ($LASTEXITCODE) { throw 'NumPy system runtime preparation failed' }
    # Only the library is used. Exclude the CLI affected by CVE-2026-82035 and
    # generated console shims which refer to the build machine's interpreter.
    $site = Join-Path $out 'runtime/Lib/site-packages'
    Remove-Item -LiteralPath "$site/pymupdf/__main__.py"
    foreach ($shim in 'f2py','httpx','idna','numpy-config','onnxruntime_test','pymupdf','uvicorn') {
        $file = Join-Path $site "bin/$shim.exe"
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
    }
}
python -B desktop/check_runtime.py "$out/runtime"
if ($LASTEXITCODE) { throw 'Install or update the Microsoft Visual C++ v14 x64 Redistributable' }
Copy-Item "$out-wv/lib/net462/*.Core.dll","$out-wv/lib/net462/*.WinForms.dll","$out-wv/runtimes/win-x64/native/WebView2Loader.dll" $out
Copy-Item "$out-wv/LICENSE.txt" "$out/WebView2-LICENSE.txt"
Copy-Item LICENSE,LICENSE-MIT.txt,desktop/engine.py $out
New-Item -ItemType Directory "$out/notices" | Out-Null
Copy-Item "$out-wv/NOTICE.txt" "$out/notices/WebView2-NOTICE.txt"
Copy-Item desktop/notices/AGPL-3.0-only.txt,desktop/notices/CPython-dependencies.txt "$out/notices"
foreach ($name in 'react','react-dom','react-router','react-router-dom','pdfjs-dist','scheduler','cookie','set-cookie-parser') {
    Get-ChildItem "frontend/node_modules/$name/LICENSE*" | ForEach-Object {
        Copy-Item $_.FullName "$out/notices/$name-$($_.Name)"
    }
}
Copy-Item backend/product "$out/backend" -Recurse -Exclude __pycache__,*.pyc
npm.cmd --prefix frontend run build -- --outDir "$out/frontend/dist"
if ($LASTEXITCODE) { throw 'Frontend build failed' }
& "$env:WINDIR/Microsoft.NET/Framework64/v4.0.30319/csc.exe" /nologo /target:winexe /platform:x64 /win32manifest:desktop\app.manifest /win32icon:frontend\public\favicon.ico "/out:$out/RAG-PDF.exe" "/reference:$out/Microsoft.Web.WebView2.Core.dll" "/reference:$out/Microsoft.Web.WebView2.WinForms.dll" desktop\Host.cs
if ($LASTEXITCODE) { throw 'Host build failed' }
Copy-Item desktop/app.config "$out/RAG-PDF.exe.config"
python desktop/inventory.py $out
if ($LASTEXITCODE) { throw 'Distribution inventory failed' }
if ($Smoke) {
    Copy-Item examples/demo/Orbit_Field_Notes.pdf "$out/fixture.pdf"
    & "$env:WINDIR/Microsoft.NET/Framework64/v4.0.30319/csc.exe" /nologo /target:exe /define:SMOKE /platform:x64 /win32manifest:desktop\app.manifest /win32icon:frontend\public\favicon.ico "/out:$out/Smoke.exe" "/reference:$out/Microsoft.Web.WebView2.Core.dll" "/reference:$out/Microsoft.Web.WebView2.WinForms.dll" desktop\Host.cs
    if ($LASTEXITCODE) { throw 'Smoke build failed' }
    Copy-Item desktop/app.config "$out/Smoke.exe.config"
    & "$out/Smoke.exe"
    if ($LASTEXITCODE) { throw 'Window smoke test failed' }
} else {
    Compress-Archive "$out/*" "$out.zip"
    if ($InstallerCompiler) {
        $digest = (Get-FileHash -LiteralPath "$out.zip").Hash
        $digest = [Convert]::ToBase64String([Convert]::FromHexString($digest))
        & $InstallerCompiler "/DPayload=$out" "/DPortableSHA=$digest" "/O$cache" "/F$(Split-Path $out -Leaf)-setup" desktop/setup.iss
        if ($LASTEXITCODE) { throw 'Installer build failed' }
        & "$PSScriptRoot/verify_setup.ps1" -Setup "$out-setup.exe" -Portable "$out.zip" -Payload $out
    }
    $stage = @('--portable', "$out.zip")
    if ($InstallerCompiler) { $stage += @('--setup', "$out-setup.exe") }
    python -B scripts/stage_downloads.py @stage
    if ($LASTEXITCODE) { throw 'Distribution verification failed' }
}
if ($KeepBuild) {
    Write-Output $out
} else {
    # Only the unique tree created above is disposable. Refuse links at any depth.
    function Remove-VerifiedBuildItem([string]$Path) {
        $item = Get-Item -Force -LiteralPath $Path
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked build item' }
        if (!$item.FullName.StartsWith("$out/", [StringComparison]::OrdinalIgnoreCase) -and
            !$item.FullName.StartsWith("$out\", [StringComparison]::OrdinalIgnoreCase) -and
            $item.FullName -notin @($out, "$out.zip", "$out-setup.exe", "$out-wv") -and
            !$item.FullName.StartsWith("$out-wv\", [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Outside this build'
        }
        if ($item.PSIsContainer) {
            foreach ($entry in $item.EnumerateFileSystemInfos()) { Remove-VerifiedBuildItem $entry.FullName }
            $item.Delete($false)
        } else { $item.Delete() }
    }
    foreach ($item in @($out, "$out.zip", "$out-setup.exe", "$out-wv")) {
        if (Test-Path -LiteralPath $item) { Remove-VerifiedBuildItem $item }
    }
}
