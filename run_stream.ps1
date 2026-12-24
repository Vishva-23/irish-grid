param([ValidateSet("Demo", "Start", "Status", "Stop")][string]$Mode = "Demo")
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$files = @('-p','irish-grid-replay','-f','compose.stream.yaml')
if ($Mode -ne 'Demo') {
    $files = @('-p','irish-grid-live','-f','compose.stream.yaml','-f','compose.live.yaml')
}
function Invoke-GridStreamCompose {
    & docker compose @files @args
    if ($LASTEXITCODE -ne 0) { throw "Stream Compose failed during $($args[0])" }
}
$report = Join-Path $PSScriptRoot 'warehouse\stream-status.txt'
$started = $false
try {
    if ($Mode -eq 'Status') {
        Invoke-GridStreamCompose ps
        Invoke-GridStreamCompose exec -T stream python3 /app/grid_stream.py status
        return
    }
    if ($Mode -eq 'Stop') {
        Invoke-GridStreamCompose stop
        return
    }
    if ($Mode -eq 'Demo') {
        New-Item -ItemType Directory -Force -Path warehouse | Out-Null
        "STARTED $([DateTime]::UtcNow.ToString('o'))" | Set-Content -Encoding utf8 -LiteralPath $report
    }
    Invoke-GridStreamCompose config --quiet
    Invoke-GridStreamCompose build stream
    if ($Mode -eq 'Start') {
        Invoke-GridStreamCompose up -d --wait --wait-timeout 180 --no-build
        Invoke-GridStreamCompose ps
        return
    }
    $started = $true
    Invoke-GridStreamCompose up -d --wait --wait-timeout 180 broker
    $output = Invoke-GridStreamCompose run --rm --no-deps -T stream demo | ForEach-Object {
        Write-Host $_
        if ($_ -match '^GRID_RESULT (.+)$') { $Matches[1] }
    }
    if (!$output -or ($output | ConvertFrom-Json).status -ne 'VERIFIED') {
        throw 'Missing verified replay result'
    }
    $output, 'STATUS: VERIFIED' | Add-Content -Encoding utf8 -LiteralPath $report
    Write-Host 'STATUS: VERIFIED'
}
catch {
    if ($Mode -eq 'Demo') {
        "STATUS: REVIEW - $($_.Exception.Message)" | Add-Content -Encoding utf8 -LiteralPath $report
    }
    throw
}
finally {
    if ($started) { & docker compose @files down }
    if ($Mode -eq 'Demo') { Write-Host "Report: $report" }
    Pop-Location
}
