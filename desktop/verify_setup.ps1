# Run on the build host while the exact Inno input tree still exists.
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Portable,
      [Parameter(Mandatory)][string]$Payload)
$ErrorActionPreference = 'Stop'
$info = (Get-Item -LiteralPath $Setup).VersionInfo
$expected = (Get-FileHash -LiteralPath $Portable).Hash
$expected = [Convert]::ToBase64String([Convert]::FromHexString($expected))
if ($info.FileVersion.Trim() -ne '1.1.0.0' -or $info.ProductName.Trim() -ne 'RAG-PDF' -or
    $info.FileDescription.Trim() -cne "RAG-PDF sha256=$expected") { throw 'Setup metadata mismatch' }
$application = (Get-Item -LiteralPath (Join-Path $Payload 'RAG-PDF.exe')).VersionInfo
if ($application.FileVersion -ne '1.1.0.0' -or $application.ProductName -ne 'RAG-PDF') { throw 'Host version' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $Portable).Path)
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $base = (Get-Item -LiteralPath $Payload).FullName
    $files = @(Get-ChildItem -LiteralPath $base -Recurse -Force -File)
    if ($files.Count -ne @($zip.Entries | Where-Object Name).Count) { throw 'Payload file count' }
    foreach ($file in $files) {
        $name = $file.FullName.Substring($base.Length+1).Replace('\','/')
        $entry = $zip.GetEntry($name)
        if (!$entry) { throw "Missing $name" }
        $stream = $entry.Open()
        try { $actual = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','') }
        finally { $stream.Dispose() }
        if ($actual -ne (Get-FileHash -LiteralPath $file.FullName).Hash) { throw "Payload differs at $name" }
    }
    Write-Output "$($files.Count) payload files verified against Inno input"
} finally { $zip.Dispose(); $sha.Dispose() }
