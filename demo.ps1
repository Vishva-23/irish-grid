$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
function Invoke-GridDocker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "Docker failed at $($args[0..1] -join ' ')" }
}
try {
    Invoke-GridDocker info --format '{{.ServerVersion}}'
    if (!(Test-Path .env)) {
        "GRID_PASSWORD=$([guid]::NewGuid().ToString('N'))" | Set-Content -Encoding ascii .env
    }
    Invoke-GridDocker compose build pipeline
    Invoke-GridDocker compose run --rm pipeline bash /opt/grid/run.sh demo
    $result = Invoke-GridDocker compose exec -T postgres psql -U grid -d grid -Atc "select periods, matched, empty_reports from analytics.daily_market where dataset='Sample'"
    if ($result -ne '48|44|2') { throw "Unexpected sample totals: $result" }
    Write-Host 'Verified 48 intervals, 44 matches and 2 empty reports.'
}
finally {
    Pop-Location
}
