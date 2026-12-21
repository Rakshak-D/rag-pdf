# Run with pwsh from a checkout. Never point the fixture at an existing library.
$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath "$PSScriptRoot/../..").FullName
$cache = New-Item -ItemType Directory -Force (Join-Path $root '.local-temp')
if ($cache.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked cache' }
$fixture = (New-Item -ItemType Directory (Join-Path $cache ('cleanup-test-' + [guid]::NewGuid()))).FullName
$script = (New-Item -ItemType Directory "$fixture/scripts").FullName + '/cleanup.ps1'
Copy-Item -LiteralPath "$root/scripts/cleanup.ps1" -Destination $script
git init -q $fixture
if ($LASTEXITCODE) { throw 'Git fixture failed' }
$out = (New-Item -ItemType Directory "$fixture/frontend/dist").FullName
Set-Content "$out/build.js" 'synthetic'
& $script
if (!(Test-Path "$out/build.js")) { throw 'Dry run deleted output' }
foreach ($file in 'data.db','chat.sqlite3','notes.pdf','offline.onnx','my.jks','.env.local','store.backup') {
    $item = New-Item -ItemType File (Join-Path $out $file)
    & $script -Apply -Idle
    if (!(Test-Path -LiteralPath $item.FullName) -or !(Test-Path "$out/build.js")) { throw 'Protected tree changed' }
    $item.Delete()
}
$lock = [IO.File]::Open("$out/build.js",'Open','Read','None')
try {
    $blocked = $false
    try { & $script -Apply -Idle } catch { $blocked = $true }
    if (!$blocked -or !(Test-Path "$out/build.js")) { throw 'Busy output' }
} finally { $lock.Dispose() }
git -C $fixture add frontend/dist/build.js
if ($LASTEXITCODE) { throw 'Cannot stage fixture' }
$blocked = $false
try { & $script -Apply -Idle } catch { $blocked = $_.Exception.Message -match 'tracked files' }
if (!$blocked) { throw 'Tracked file protection' }
git -C $fixture rm --cached -q frontend/dist/build.js
& $script -Apply -Idle
if (Test-Path $out) { throw 'Disposable output retained' }
function Remove-TestEntry([IO.FileSystemInfo]$Entry) {
    if (!(($Entry.FullName + '\').StartsWith($fixture + '\')) -or
        $Entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected test path' }
    if ($Entry -is [IO.DirectoryInfo]) {
        foreach ($child in $Entry.EnumerateFileSystemInfos()) { Remove-TestEntry $child }
        $Entry.Delete($false)
    } else {
        $Entry.IsReadOnly = $false
        $Entry.Delete()
    }
}
Remove-TestEntry (Get-Item -LiteralPath $fixture)
'Cleanup protections passed'
