# Converts every DWG and DXF under a folder with lcspc, next to the source, and reports each result.
#   .\Convert-Folder.ps1 D:\drawings
# lcspc must be activated on this machine first: lcspc license activate LXD-XXXX-XXXX-XXXX-XXXX
param([Parameter(Mandatory)][string]$Folder)
$ok = 0; $failed = 0

foreach ($src in Get-ChildItem $Folder -Recurse -File -Include *.dwg, *.dxf) {
    $out = [IO.Path]::ChangeExtension($src.FullName, '.lcsp')
    if ((Test-Path $out) -and (Get-Item $out).LastWriteTime -gt $src.LastWriteTime) { continue }
    lcspc compile $src.FullName -o $out --json | Set-Content "$out.json" -Encoding utf8
    switch ($LASTEXITCODE) {
        0 { $ok++; "ok      $($src.FullName)" }
        2 { $failed++; "skip    $($src.FullName) (not a drawing this version reads)" }
        3 { $failed++; "failed  $($src.FullName) (damaged, or not really a DWG)" }
        4 { $failed++; "timeout $($src.FullName)" }
        6 { "lcspc is not licensed on this machine: run 'lcspc license status'"; exit 6 }
        default { $failed++; "error   $($src.FullName) (exit $LASTEXITCODE, see $out.json)" }
    }
}

"$ok converted, $failed not converted"
