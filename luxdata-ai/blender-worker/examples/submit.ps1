<#
.SYNOPSIS
    Submit a job file, follow its progress, print the result.

.EXAMPLE
    .\submit.ps1 -JobFile .\script_job.json -Token $env:BW_TOKEN
    .\submit.ps1 -JobFile .\inspect_job.json -BaseUrl http://127.0.0.1:8777 -NoAuth
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $JobFile,
    [string] $BaseUrl = 'http://127.0.0.1:8777',
    [string] $Token = $env:BW_TOKEN,
    [switch] $NoAuth,
    [int] $PollSeconds = 2
)

$ErrorActionPreference = 'Stop'

$headers = @{}
if (-not $NoAuth) {
    if (-not $Token) { throw 'Pass -Token or set $env:BW_TOKEN (or use -NoAuth).' }
    $headers['Authorization'] = "Bearer $Token"
}

$body = Get-Content $JobFile -Raw
$job = Invoke-RestMethod -Method Post -Uri "$BaseUrl/jobs" -Headers $headers `
                         -ContentType 'application/json' -Body $body
Write-Host "submitted $($job.id)  [$($job.type)]  $($job.label)" -ForegroundColor Cyan

$terminal = @('succeeded', 'failed', 'cancelled', 'timeout', 'interrupted')
while ($true) {
    Start-Sleep -Seconds $PollSeconds
    $job = Invoke-RestMethod -Uri "$BaseUrl/jobs/$($job.id)" -Headers $headers
    $pct = if ($null -ne $job.progress.fraction) { "{0,5:P0}" -f $job.progress.fraction } else { '    -' }
    Write-Host ("  {0}  {1}  {2}" -f $job.status.PadRight(10), $pct, $job.progress.message)
    if ($terminal -contains $job.status) { break }
}

Write-Host ''
if ($job.status -eq 'succeeded') {
    Write-Host "succeeded in $($job.duration_sec)s" -ForegroundColor Green
    $job.result | ConvertTo-Json -Depth 12
    if ($job.artifacts.Count) {
        Write-Host "`nartifacts:" -ForegroundColor Cyan
        $job.artifacts | ForEach-Object { "  $($_.path)  ($($_.bytes) bytes)" }
    }
}
else {
    Write-Host "$($job.status): $($job.error)" -ForegroundColor Red
    Write-Host "`n--- last of the log ---" -ForegroundColor DarkGray
    (Invoke-WebRequest -Uri "$BaseUrl/jobs/$($job.id)/log?tail=4000" -Headers $headers).Content
    exit 1
}
