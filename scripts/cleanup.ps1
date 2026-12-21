# Dry run by default. Only disposable output locations belong here.
param([switch]$Apply, [switch]$Idle)
if ($Apply -and !$Idle) { throw 'Stop builds, test servers and running previews first. Use -Idle to confirm.' }
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..') -Force).FullName
$prefix = $root + [IO.Path]::DirectorySeparatorChar
$targets = @('android/app/build','android/build','frontend/dist','.local-temp/e2e-product-results',
    '.local-test-tmp/pytest','.local-cache/pytest','.ruff_cache')
function Get-OutputEntries([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if (!$item.FullName.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase) -or
        ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Unsafe output path $Path" }
    if ($item.PSIsContainer) {
        foreach ($entry in $item.EnumerateFileSystemInfos()) { Get-OutputEntries $entry.FullName }
    } elseif ($item.Extension -in '.jks','.keystore','.pfx','.pem','.dpapi','.key','.bundle','.p12','.der','.pdf',
        '.sqlite','.sqlite3','.db','.db3','.backup','.bak','.zip','.7z','.tar','.gz','.rar','.docx',
        '.gguf','.safetensors','.onnx','.pt','.tflite','.bin','.weights','.kdbx','.gpg','.crt' -or
        $item.Name -match '(?i)^\.env|(?:-shm|-wal|-journal)$|credential|password|secret|recovery|keystore') {
        throw "Protected file $Path"
    }
    $item
}
foreach ($target in $targets) {
    $path = $root
    foreach ($part in $target.Split('/')) {
        $path = Join-Path $path $part
        if ((Test-Path -LiteralPath $path) -and
            ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Linked output $path"
        }
    }
    if (!(Test-Path -LiteralPath $path)) { continue }
    $tracked = git -C $root ls-files -- $target
    if ($LASTEXITCODE -or $tracked) { throw "Check tracked files under $target" }
    try { $entries = @(Get-OutputEntries $path) }
    catch {
        Write-Warning "Preserving $target. $($_.Exception.Message)"
        continue
    }
    $files = @($entries | Where-Object { !$_.PSIsContainer })
    $size = ($files | Measure-Object -Property Length -Sum).Sum
    Write-Output "$target  $($files.Count) files  $size bytes"
    if ($Apply) {
        # Reject the entire tree before deletion if a file is held open.
        foreach ($file in $files) {
            $handle = [IO.File]::Open($file.FullName,'Open','Read','None')
            $handle.Dispose()
        }
        foreach ($entry in $entries) {
            for ($parent = [IO.Path]::GetDirectoryName($entry.FullName); $parent -and $parent.Length -gt $root.Length;
                    $parent = [IO.Path]::GetDirectoryName($parent)) {
                if ((Get-Item -LiteralPath $parent -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                    throw 'Changed ancestor'
                }
            }
            $entry.Refresh()
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Changed path' }
            if ($entry.PSIsContainer) { $entry.Delete($false) } else { $entry.Delete() }
        }
    }
}
if (!$Apply) { Write-Output 'Dry run. All other paths, including recovery and user data, are excluded.' }
