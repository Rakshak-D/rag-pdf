# Dry run by default. Only disposable output locations belong here.
param([switch]$Apply)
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
    } elseif ($item.Extension -in '.jks','.keystore','.pfx','.pem','.dpapi','.key','.bundle') {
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
        foreach ($entry in $entries) {
            $entry.Refresh()
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Changed path' }
            if ($entry.PSIsContainer) { $entry.Delete($false) } else { $entry.Delete() }
        }
    }
}
if (!$Apply) { Write-Output 'Dry run. All other paths, including recovery and user data, are excluded.' }
