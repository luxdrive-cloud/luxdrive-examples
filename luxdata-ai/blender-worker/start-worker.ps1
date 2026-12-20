<#
.SYNOPSIS
    Start the Blender batch worker, creating its virtualenv on first run.

.EXAMPLE
    .\start-worker.ps1
    .\start-worker.ps1 -Port 9000 -Concurrency 4
    .\start-worker.ps1 -Reinstall
#>
[CmdletBinding()]
param(
    [string] $BlenderExe,
    [string] $DataDir,
    [string] $BindHost,
    [int]    $Port,
    [int]    $Concurrency,
    [string] $Token,
    [switch] $NoAuth,
    [switch] $Reinstall
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$venv = Join-Path $root '.venv'
$python = Join-Path $venv 'Scripts\python.exe'

function Resolve-Uv {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $packages = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    if (Test-Path $packages) {
        $found = Get-ChildItem $packages -Filter 'astral-sh.uv*' -Directory -ErrorAction SilentlyContinue |
                 ForEach-Object { Join-Path $_.FullName 'uv.exe' } |
                 Where-Object { Test-Path $_ } |
                 Select-Object -First 1
        if ($found) { return $found }
    }
    return $null
}

if ($Reinstall -and (Test-Path $venv)) {
    Write-Host '[start-worker] removing existing .venv' -ForegroundColor Yellow
    Remove-Item $venv -Recurse -Force
}

if (-not (Test-Path $python)) {
    $uv = Resolve-Uv
    if ($uv) {
        Write-Host "[start-worker] creating .venv with $uv"
        & $uv venv $venv
        if (-not $?) { throw 'uv venv failed' }
        & $uv pip install --python $python -e "$root[dev]"
        if (-not $?) { throw 'uv pip install failed' }
    }
    else {
        Write-Host '[start-worker] uv not found, falling back to python -m venv'
        & python -m venv $venv
        if (-not $?) { throw 'python -m venv failed' }
        & $python -m pip install --upgrade pip
        & $python -m pip install -e "$root[dev]"
        if (-not $?) { throw 'pip install failed' }
    }
}

# Command-line arguments win over .env, which wins over the built-in defaults.
if ($BlenderExe)  { $env:BW_BLENDER_EXE = $BlenderExe }
if ($DataDir)     { $env:BW_DATA_DIR = $DataDir }
if ($BindHost)    { $env:BW_HOST = $BindHost }
if ($Port)        { $env:BW_PORT = "$Port" }
if ($Concurrency) { $env:BW_CONCURRENCY = "$Concurrency" }
if ($Token)       { $env:BW_TOKEN = $Token }
if ($NoAuth)      { $env:BW_AUTH_DISABLED = 'true' }

Push-Location $root
try {
    & $python -m blender_worker
}
finally {
    Pop-Location
}
