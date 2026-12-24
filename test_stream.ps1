# Verify Compose isolation and error propagation without a running Docker engine.
$ErrorActionPreference = 'Stop'
$testRoot = Join-Path $PSScriptRoot ('warehouse\stream-test-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $testRoot | Out-Null
$runner = Join-Path $testRoot 'run_stream.ps1'
$report = Join-Path $testRoot 'warehouse\stream-status.txt'
$calls = New-Object System.Collections.ArrayList
function docker {
    $global:LASTEXITCODE = 0
    $command = $args -join ' '
    [void]$calls.Add($command)
    if ($command -match ' run --rm ') {
        if ($failReplay) { $global:LASTEXITCODE = 1; return }
        'GRID_RESULT {"status":"VERIFIED"}'
    }
}
try {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'run_stream.ps1') -Destination $runner
    $failReplay = $false
    & $runner *> $null
    if ((Get-Content -LiteralPath $report -Tail 1) -ne 'STATUS: VERIFIED' -or
        $calls[-1] -notmatch 'irish-grid-replay .* down$') { throw 'Incorrect demo cleanup or report' }
    $failReplay = $true
    try {
        & $runner *> $null
        throw 'Expected a failed run'
    } catch {
        if ($_.Exception.Message -notlike 'Stream Compose failed during run*') { throw }
    }
    if ((Get-Content -LiteralPath $report -Tail 1) -notlike 'STATUS: REVIEW*' -or
        $calls[-1] -notmatch ' down$') { throw 'Failed replay retained a success report or broker' }
    $calls.Clear()
    foreach ($mode in @('Start','Status','Stop')) { & $runner -Mode $mode *> $null }
    foreach ($line in $calls) {
        if ($line -notmatch 'compose -p irish-grid-live -f compose.stream.yaml -f compose.live.yaml ' -or
            $line -match ' down| --volumes') { throw "Unexpected live action $line" }
    }
    if ($calls[-1] -notmatch ' stop$') { throw 'Live project did not stop' }
    Write-Host 'PASS: demo report, failure, cleanup and live project isolation'
} finally {
    foreach ($file in @($runner,$report)) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
    }
    $folder = Join-Path $testRoot 'warehouse'
    if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder }
    Remove-Item -LiteralPath $testRoot
}
