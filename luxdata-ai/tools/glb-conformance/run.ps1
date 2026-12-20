<#
.SYNOPSIS
    Prove the C# GLB stamper and the Python one still agree.

.DESCRIPTION
    There are two implementations of the GLB stamp on purpose: Python drives the
    batch pipeline (ten floor sets, spatial split), C# lets the Revit add-in
    finish a single export in process without a Python install on the Revit host.
    Two implementations of the same file format drift silently - the GLB still
    loads, the ids are just subtly wrong - so this runs both over one input and
    diffs every node's extras and the whole stamp block.

    Expected differences, and only these: `stampVersion` (1 vs 2) and the
    `bakedParameters` manifest that only the C# side writes.

.EXAMPLE
    .\run.ps1
    .\run.ps1 -Glb ..\..\data\geometry\sp2f.glb
#>
[CmdletBinding()]
param(
    [string] $Glb     = "$PSScriptRoot\..\..\data\geometry\sp1f.glb",
    [string] $Extract = "$PSScriptRoot\..\..\data\extract\mep_all_v5.json",
    [string] $Stamp   = "$PSScriptRoot\..\..\data\geometry\faball.stamp.json",
    [string] $WorkDir = "$env:TEMP\bimtwin-glb-conformance"
)

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'

foreach ($required in $Glb, $Extract) {
    if (-not (Test-Path $required)) { throw "not found: $required" }
}

New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
$pyGlb = Join-Path $WorkDir 'py_in.glb'
$csGlb = Join-Path $WorkDir 'cs_in.glb'
Copy-Item $Glb $pyGlb -Force
Copy-Item $Glb $csGlb -Force

$tools = Resolve-Path "$PSScriptRoot\.."

Write-Host '=== python ===' -ForegroundColor Cyan
& python "$tools\glb_stamp.py" $pyGlb --extract $Extract --geometry-stamp $Stamp
if ($LASTEXITCODE -ne 0) { throw "python glb_stamp.py failed ($LASTEXITCODE)" }
& python "$tools\glb_element_ids.py" $pyGlb (Join-Path $WorkDir 'py_ids.json')
if ($LASTEXITCODE -ne 0) { throw "python glb_element_ids.py failed ($LASTEXITCODE)" }

Write-Host '=== c# ===' -ForegroundColor Cyan
& dotnet run -c Release --project $PSScriptRoot -- stamp $csGlb $Extract $Stamp (Join-Path $WorkDir 'cs_ids.json')
if ($LASTEXITCODE -ne 0) { throw "C# stamper failed ($LASTEXITCODE)" }

Write-Host '=== diff ===' -ForegroundColor Cyan
& python "$PSScriptRoot\compare.py" $WorkDir
exit $LASTEXITCODE
