<#
.SYNOPSIS
    Exercise the BimTwin Revit bridge directly over TCP.

.DESCRIPTION
    Speaks the same JSON-RPC dialect as the npm MCP server, so it verifies the
    bridge without the MCP layer in the way. When something is broken this
    tells you which side it is on.

.EXAMPLE
    .\test-bridge.ps1
    .\test-bridge.ps1 -Method analyze_model_statistics
    .\test-bridge.ps1 -Method bimtwin_export_model -ParamsJson '{"limit":50,"includeParameters":false}' -OutFile model.json
#>
[CmdletBinding()]
param(
    [string] $Method = '',
    [string] $ParamsJson = '{}',
    [string] $BridgeHost = '127.0.0.1',
    [int]    $Port = 8080,
    [int]    $TimeoutSeconds = 180,
    [string] $OutFile
)

$ErrorActionPreference = 'Stop'

function Invoke-Bridge {
    param([string] $Name, [string] $Json, [int] $Timeout)

    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $connect = $client.BeginConnect($BridgeHost, $Port, $null, $null)
        if (-not $connect.AsyncWaitHandle.WaitOne(5000)) {
            throw "could not connect to ${BridgeHost}:${Port} within 5s - is Revit running with the add-in loaded?"
        }
        $client.EndConnect($connect)

        $request = @{
            jsonrpc = '2.0'
            method  = $Name
            params  = (ConvertFrom-Json $Json)
            id      = [guid]::NewGuid().ToString()
        } | ConvertTo-Json -Depth 20 -Compress

        $stream = $client.GetStream()
        $stream.ReadTimeout = $Timeout * 1000
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($request)
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush()

        # No length framing on this protocol: read until the accumulated text
        # parses as JSON, exactly as the npm client does.
        $buffer = New-Object byte[] 65536
        $accumulated = New-Object System.IO.MemoryStream
        while ($true) {
            $read = $stream.Read($buffer, 0, $buffer.Length)
            if ($read -le 0) { break }
            $accumulated.Write($buffer, 0, $read)
            $text = [System.Text.Encoding]::UTF8.GetString($accumulated.ToArray())
            try { ConvertFrom-Json $text -ErrorAction Stop | Out-Null; return $text } catch { }
        }
        $final = [System.Text.Encoding]::UTF8.GetString($accumulated.ToArray())
        if ([string]::IsNullOrWhiteSpace($final)) { throw 'bridge closed the connection without responding' }
        return $final
    }
    finally {
        $client.Close()
    }
}

if ($Method) {
    $raw = Invoke-Bridge -Name $Method -Json $ParamsJson -Timeout $TimeoutSeconds
    if ($OutFile) {
        [System.IO.File]::WriteAllText($OutFile, $raw, [System.Text.UTF8Encoding]::new($false))
        $kb = [math]::Round(((Get-Item $OutFile).Length / 1KB), 1)
        Write-Host "wrote $OutFile ($kb KB)" -ForegroundColor Green
        $parsed = ConvertFrom-Json $raw
        if ($parsed.error) { Write-Host "ERROR: $($parsed.error.message)" -ForegroundColor Red; exit 1 }
        if ($parsed.result.counts) { $parsed.result.counts | ConvertTo-Json }
        if ($parsed.result.quality) { Write-Host "`n-- topology quality --"; $parsed.result.quality | ConvertTo-Json -Depth 3 }
    }
    else {
        ConvertFrom-Json $raw | ConvertTo-Json -Depth 12
    }
    exit 0
}

# Default: smoke-test the read-only surface.
$checks = @(
    @{ m = 'bridge_info';              p = '{}' },
    @{ m = 'say_hello';                p = '{"message":"BimTwin bridge check"}' },
    @{ m = 'get_current_view_info';    p = '{}' },
    @{ m = 'get_current_view_elements';p = '{"limit":3}' },
    @{ m = 'get_selected_elements';    p = '{}' },
    @{ m = 'not_a_real_method';        p = '{}' }
)

$failed = 0
foreach ($c in $checks) {
    Write-Host ("=" * 70)
    Write-Host $c.m -ForegroundColor Cyan
    try {
        $raw = Invoke-Bridge -Name $c.m -Json $c.p -Timeout 60
        $parsed = ConvertFrom-Json $raw
        if ($parsed.error) {
            # not_a_real_method is expected to come back as a JSON-RPC error
            if ($c.m -eq 'not_a_real_method') {
                Write-Host "  OK (rejected as expected): $($parsed.error.message)" -ForegroundColor Green
            }
            else {
                Write-Host "  ERROR: $($parsed.error.message)" -ForegroundColor Red
                $failed++
            }
        }
        else {
            if ($c.m -eq 'not_a_real_method') {
                Write-Host '  UNEXPECTED: unknown method was accepted' -ForegroundColor Red
                $failed++
            }
            else {
                Write-Host '  OK' -ForegroundColor Green
                $parsed.result | ConvertTo-Json -Depth 4 -Compress | Select-Object -First 1
            }
        }
    }
    catch {
        Write-Host "  FAILED: $_" -ForegroundColor Red
        $failed++
    }
}

Write-Host ("=" * 70)
if ($failed -gt 0) { Write-Host "$failed check(s) failed" -ForegroundColor Red; exit 1 }
Write-Host 'all checks passed' -ForegroundColor Green
