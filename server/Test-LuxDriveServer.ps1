<#
.SYNOPSIS
    Checks a LUXDrive server after installing or upgrading it, and that the examples can reach it.

.DESCRIPTION
    Read-only: it only sends GET requests. Without a token it checks that the server, its database and the
    Web Admin answer. With LUXDRIVE_TOKEN (a personal access token with projects.read) it also signs in to the
    public API the way the SDKs do and shows who you are, the server's license and how many projects you can see.

    Windows PowerShell 5.1 or PowerShell 7.

.EXAMPLE
    $env:LUXDRIVE_URL = 'https://drive.example.com'
    $env:LUXDRIVE_TOKEN = 'lxd_pat_...'
    ./Test-LuxDriveServer.ps1
#>
param(
    [string]$Url = $env:LUXDRIVE_URL
)

$ErrorActionPreference = 'Stop'
if (-not $Url) { Write-Host 'Set LUXDRIVE_URL (or pass -Url) to the address of your server.'; exit 2 }
$Url = $Url.TrimEnd('/')
$failed = 0

function Check([string]$Name, [scriptblock]$Test) {
    try {
        $detail = & $Test
        Write-Host ("  ok    {0}{1}" -f $Name, $(if ($detail) { " - $detail" }))
    } catch {
        $script:failed++
        $message = if ($_.ErrorDetails -and $_.ErrorDetails.Message) { $_.ErrorDetails.Message } else { $_.Exception.Message }
        Write-Host ("  FAIL  {0} - {1}" -f $Name, $message)
    }
}

function Get-Page([string]$Path, [hashtable]$Headers = @{}) {
    Invoke-WebRequest -Uri ($Url + $Path) -Headers $Headers -UseBasicParsing -TimeoutSec 30
}

Write-Host "LUXDrive server at $Url"
Check 'server and database' {
    $ready = (Get-Page '/health/ready').Content | ConvertFrom-Json
    if ($ready.status -ne 'ready') { throw "status $($ready.status)" }
    "database $($ready.database)"
}
Check 'Web Admin' {
    $page = Get-Page '/'
    if ($page.Content -notmatch 'id="root"') { throw 'the page at / is not the Web Admin' }
}
Check 'API description (OpenAPI)' {
    $spec = (Get-Page '/openapi/v1.json').Content | ConvertFrom-Json
    "$(@($spec.paths.PSObject.Properties).Count) paths"
}

if (-not $env:LUXDRIVE_TOKEN) {
    Write-Host '  skip  API sign-in: set LUXDRIVE_TOKEN to a personal access token to check it too'
} else {
    $auth = @{ Authorization = "Bearer $($env:LUXDRIVE_TOKEN)" }
    Check 'API sign-in (/api/v1/me)' {
        $me = (Get-Page '/api/v1/me' $auth).Content | ConvertFrom-Json
        $license = if ($me.PSObject.Properties['serverLicense'] -and $me.serverLicense) {
            $edition = if ($me.serverLicense.developer) { 'Developer license' } elseif ($me.serverLicense.edition) { 'SDK edition' } else { 'license' }
            "$edition, modules: $(if (@($me.serverLicense.modules).Count) { @($me.serverLicense.modules) -join ', ' } else { 'core' })"
        } else { 'no license information' }
        "$($me.email); $license"
    }
    Check 'projects you can see (/api/v1/projects)' {
        $body = (Get-Page '/api/v1/projects?limit=100' $auth).Content | ConvertFrom-Json
        $items = if ($body -is [array]) { $body } elseif ($body.PSObject.Properties['items']) { $body.items } else { @() }
        "$(@($items).Count)"
    }
}

if ($failed) { Write-Host "$failed check(s) failed."; exit 1 }
Write-Host 'All checks passed. The examples in this repository work against this server with the same LUXDRIVE_URL.'
