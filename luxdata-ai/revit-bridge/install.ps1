<#
.SYNOPSIS
    Build the BimTwin Revit 2027 bridge and install it for the current user.

.DESCRIPTION
    Revit loads add-ins at startup only, so Revit must be restarted after this
    script runs. The script refuses to overwrite a live DLL rather than failing
    halfway through.

.EXAMPLE
    .\install.ps1
    .\install.ps1 -RevitDir "C:\Program Files\Autodesk\Revit 2027\"
    .\install.ps1 -Port 18080     # when something else uses 8080
    .\install.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string] $RevitDir = "D:\Program Files\Autodesk\Revit 2027",
    [string] $Configuration = "Release",
    [ValidateRange(1, 65535)]
    [int] $Port = 8080,
    [switch] $Uninstall,
    [switch] $SkipBuild
)

$ErrorActionPreference = 'Stop'

$projectDir = $PSScriptRoot
$addinsDir  = Join-Path $env:APPDATA 'Autodesk\Revit\Addins\2027'
$targetDir  = Join-Path $addinsDir 'BimTwinBridge'
$manifest   = Join-Path $addinsDir 'BimTwin.RevitBridge.addin'

# Pre-rename install. Leaving it behind is not harmless: Revit loads EVERY
# manifest in this folder, both declare the same ClientId, and both try to bind
# port 8080 - so whichever wins is a coin toss and the loser's error is
# confusing. The old DLL also still answers the old `fabtwin_export_*` method
# names, which looks like the rename silently failed.
$legacyTargetDir = Join-Path $addinsDir 'FabTwinBridge'
$legacyManifest  = Join-Path $addinsDir 'FabTwin.RevitBridge.addin'

if ($Uninstall) {
    foreach ($f in @($manifest, $legacyManifest)) {
        if (Test-Path $f) { Remove-Item $f -Force; Write-Host "removed $f" }
    }
    foreach ($d in @($targetDir, $legacyTargetDir)) {
        if (Test-Path $d) { Remove-Item $d -Recurse -Force; Write-Host "removed $d" }
    }
    Write-Host 'Uninstalled. Restart Revit to unload.' -ForegroundColor Green
    Write-Host "Settings kept at $env:APPDATA\BimTwin\export-settings.json" -ForegroundColor DarkGray
    exit 0
}

# Revit holds the DLL open once loaded; copying over it fails with a confusing
# access error, so say so plainly up front. Checked for BOTH installs - a loaded
# FabTwinBridge\*.dll blocks removing the legacy folder just as hard.
#
# Ask the filesystem, not the process list. `Get-Process -Name Revit` matches
# EVERY installed version, so with Revit 2026 open for other work it refused to
# install a 2027 add-in that nothing had open. An exclusive-open attempt answers
# the question that actually matters: can this file be replaced right now.
function Test-FileLocked([string] $path) {
    if (-not (Test-Path $path)) { return $false }
    try {
        $stream = [System.IO.File]::Open($path, 'Open', 'ReadWrite', 'None')
        $stream.Close()
        return $false
    } catch { return $true }
}

$locked = @(
    (Join-Path $targetDir 'BimTwin.RevitBridge.dll'),
    (Join-Path $legacyTargetDir 'FabTwin.RevitBridge.dll')
) | Where-Object { Test-FileLocked $_ }

if ($locked) {
    Write-Host 'An installed build is loaded and cannot be replaced:' -ForegroundColor Yellow
    $locked | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
    Write-Host 'Close the Revit that has it loaded, then re-run this script.' -ForegroundColor Yellow
    Write-Host ''
    Write-Host 'Holding it open:' -ForegroundColor DarkGray
    Get-Process -Name 'Revit' -ErrorAction SilentlyContinue |
        ForEach-Object { Write-Host "  pid $($_.Id)  $($_.MainWindowTitle)" -ForegroundColor DarkGray }
    exit 1
}

# A trailing backslash here would escape the closing quote when handed to
# MSBuild and silently absorb the following argument.
$RevitDir = $RevitDir.TrimEnd('\')

if (-not (Test-Path (Join-Path $RevitDir 'RevitAPI.dll'))) {
    throw "RevitAPI.dll not found in '$RevitDir'. Pass -RevitDir with the correct path."
}

if (-not $SkipBuild) {
    Write-Host "building ($Configuration) against $RevitDir" -ForegroundColor Cyan
    & dotnet build (Join-Path $projectDir 'BimTwin.RevitBridge.csproj') `
        -c $Configuration --nologo "-p:RevitDir=$RevitDir"
    if ($LASTEXITCODE -ne 0) { throw "build failed (exit $LASTEXITCODE)" }
}

$buildOutput = Join-Path $projectDir "bin\$Configuration"
if (-not (Test-Path (Join-Path $buildOutput 'BimTwin.RevitBridge.dll'))) {
    throw "build output not found at $buildOutput"
}

# Remove the pre-rename install before writing the new one, so the folder is
# never left holding two manifests.
if (Test-Path $legacyManifest) {
    Remove-Item $legacyManifest -Force
    Write-Host "removed pre-rename manifest $legacyManifest" -ForegroundColor DarkYellow
}
if (Test-Path $legacyTargetDir) {
    Remove-Item $legacyTargetDir -Recurse -Force
    Write-Host "removed pre-rename assembly dir $legacyTargetDir" -ForegroundColor DarkYellow
}

New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
Copy-Item (Join-Path $buildOutput '*') $targetDir -Recurse -Force
Set-Content (Join-Path $targetDir 'port.txt') $Port -Encoding ascii
Copy-Item (Join-Path $projectDir 'BimTwin.RevitBridge.addin') $manifest -Force

Write-Host ''
Write-Host 'Installed:' -ForegroundColor Green
Write-Host "  manifest : $manifest"
Write-Host "  assembly : $targetDir\BimTwin.RevitBridge.dll"
Write-Host ''
Write-Host 'Restart Revit 2027. Then check the BimTwin ribbon tab, or run:' -ForegroundColor Cyan
Write-Host "  Test-NetConnection 127.0.0.1 -Port $Port"
