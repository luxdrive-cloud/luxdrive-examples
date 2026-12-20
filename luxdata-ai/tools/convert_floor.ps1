<#
.SYNOPSIS
    Revit 3D view -> FBX -> GLB -> stamped UniqueIds -> id sidecar, for one floor.

.DESCRIPTION
    Chains the services that already exist:
      1. the Revit bridge exports the named 3D view to FBX, plus a
         <name>.stamp.json naming the document revision
      2. blender-worker converts FBX to GLB
      3. glb_stamp.py writes Revit UniqueIds into the GLB's node extras
      4. glb_element_ids.py reads both identities back into a sidecar

    Step 3 is what makes the result durable. Revit's FBX exporter can only put
    [ElementId] in the node names, and ElementIds are reassigned when a model is
    reworked - so without this step the geometry/asset join is valid for exactly
    one document revision and silently wrong afterwards. The stamp pairs the two
    exports and refuses the job if they are from different revisions.

    Steps 3 and 4 read the GLB container directly rather than re-opening the
    model in Blender: parsing 7 MB of JSON takes milliseconds where a Blender
    round trip takes ten seconds.

.EXAMPLE
    .\convert_floor.ps1 -Floor 2F
    .\convert_floor.ps1 -Floor ALL -ViewName "■Integration - 3DView - ALL" -Name faball
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $Floor,
    [string] $ViewName,
    [string] $Name,
    # Defaults are relative to this script, so the folder can live anywhere.
    [string] $GeometryDir = (Join-Path $PSScriptRoot '..\data\geometry'),
    [string] $BridgeDir = (Join-Path $PSScriptRoot '..\revit-bridge'),
    # The asset extract is the only artefact carrying elementId AND uniqueId
    # together, so it is what the stamping step translates through.
    [string] $Extract = (Join-Path $PSScriptRoot '..\data\extract\mep_all_v5.json'),
    [string] $WorkerUrl = "http://127.0.0.1:8777",
    [string] $WorkerToken = "bimtwin",
    [switch] $SkipExport,
    [switch] $SkipStamp
)

$ErrorActionPreference = 'Stop'

if (-not $ViewName) { $ViewName = "$Floor - Integration - 3DView" }
if (-not $Name)     { $Name = "fab" + $Floor.ToLower() }

$fbx = Join-Path $GeometryDir "$Name.fbx"
$glb = Join-Path $GeometryDir "$Name.glb"
$ids = Join-Path $GeometryDir "${Name}_ids.json"
$stamp = Join-Path $GeometryDir "$Name.stamp.json"

New-Item -ItemType Directory -Force -Path $GeometryDir | Out-Null

# --- 1. Revit -> FBX ------------------------------------------------------
if (-not $SkipExport) {
    Write-Host "[$Floor] exporting '$ViewName'" -ForegroundColor Cyan
    $params = @{ folder = $GeometryDir; name = $Name; viewName = $ViewName } | ConvertTo-Json -Compress
    Push-Location $BridgeDir
    try {
        $raw = & .\test-bridge.ps1 -Method bimtwin_export_geometry -ParamsJson $params -TimeoutSeconds 1800
        $parsed = ($raw | Out-String) | ConvertFrom-Json
    }
    finally { Pop-Location }

    if ($parsed.error) { throw "[$Floor] Revit export failed: $($parsed.error.message)" }
    # No ?? here: Windows PowerShell 5.1 has no null-coalescing operator, and
    # this script has to run under whichever shell the operator happens to use.
    $revision = "unknown"
    if ($parsed.result.document.versionGuid) { $revision = $parsed.result.document.versionGuid }
    $saves = "?"
    if ($null -ne $parsed.result.document.numberOfSaves) { $saves = $parsed.result.document.numberOfSaves }
    Write-Host ("[$Floor] fbx {0:N1} MB  revision {1} (save #{2})" -f `
        ($parsed.result.bytes / 1MB), $revision, $saves)
    if ($parsed.result.document.isModified) {
        Write-Warning ("[$Floor] the model has unsaved edits, so its revision stamp " +
                       "names the previous save. Save in Revit before exporting if the " +
                       "pairing needs to be provable.")
    }
}

if (-not (Test-Path $fbx)) { throw "[$Floor] FBX not found: $fbx" }

# --- 2. FBX -> GLB via blender-worker -------------------------------------
Write-Host "[$Floor] converting to glb"
$headers = @{ Authorization = "Bearer $WorkerToken" }
$body = @{
    type   = "convert"
    label  = "$Floor fbx -> glb"
    params = @{ source = $fbx; target = $glb; export_materials = $true }
    timeout_sec = 1800
} | ConvertTo-Json -Depth 6

$job = Invoke-RestMethod -Method Post -Uri "$WorkerUrl/jobs" -Headers $headers `
                         -ContentType 'application/json' -Body $body
$terminal = @('succeeded', 'failed', 'cancelled', 'timeout', 'interrupted')
while ($true) {
    Start-Sleep -Seconds 3
    $job = Invoke-RestMethod -Uri "$WorkerUrl/jobs/$($job.id)" -Headers $headers
    if ($terminal -contains $job.status) { break }
}
if ($job.status -ne 'succeeded') {
    throw "[$Floor] conversion $($job.status): $($job.error)"
}
Write-Host ("[$Floor] glb {0:N1} MB  objects {1}  triangles {2:N0}  ({3}s)" -f `
    ($job.result.export.bytes / 1MB), $job.result.scene.objects, `
    $job.result.scene.triangles, $job.duration_sec)

# --- 3. UniqueIds + revision stamp into the GLB ---------------------------
# Deliberately after the conversion and after any split: Blender only
# round-trips glTF node extras when asked to, and the file-level stamp never
# survives an import/export at all. Stamping last is the only reliable order.
if (-not $SkipStamp) {
    Write-Host "[$Floor] stamping uniqueIds"
    if (-not (Test-Path $Extract)) {
        throw "[$Floor] asset extract not found: $Extract. It is what supplies the " +
              "elementId -> uniqueId map; run bimtwin_export_model first, or pass -SkipStamp " +
              "to leave the GLB joinable on elementId only."
    }
    $stampArgs = @((Join-Path $PSScriptRoot "glb_stamp.py"), $glb, "--extract", $Extract)
    if (Test-Path $stamp) { $stampArgs += @("--geometry-stamp", $stamp) }
    else {
        Write-Warning ("[$Floor] no $([IO.Path]::GetFileName($stamp)) beside the FBX, so the " +
                       "geometry revision cannot be verified. Re-export with a bridge build " +
                       "that writes it.")
    }
    & python @stampArgs
    if ($LASTEXITCODE -ne 0) { throw "[$Floor] stamping failed" }
}

# --- 4. GLB -> id sidecar -------------------------------------------------
& python (Join-Path $PSScriptRoot "glb_element_ids.py") $glb $ids
if ($LASTEXITCODE -ne 0) { throw "[$Floor] id extraction failed" }

[pscustomobject]@{
    Floor     = $Floor
    Glb       = $glb
    Ids       = $ids
    Stamp     = if (Test-Path $stamp) { $stamp } else { $null }
    Triangles = $job.result.scene.triangles
    Bytes     = $job.result.export.bytes
}
