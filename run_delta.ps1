# Reuse a project-local Python 3.11-3.13 environment. No Docker changes.
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot 'warehouse\delta-env\Scripts\python.exe'
$report = Join-Path $PSScriptRoot 'warehouse\delta-status.txt'
function Invoke-GridDeltaPython {
    & $python @args
    if ($LASTEXITCODE -ne 0) { throw "Delta command failed during $($args[0])" }
}
try {
    New-Item -ItemType Directory -Force -Path warehouse | Out-Null
    "STARTED $([DateTime]::UtcNow.ToString('o'))" | Set-Content -Encoding utf8 -LiteralPath $report
    if (!(Test-Path -LiteralPath $python)) {
        & python -m venv warehouse\delta-env
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the Delta environment' }
    }
    Invoke-GridDeltaPython -m pip install --disable-pip-version-check --only-binary=:all: -r requirements-delta.txt
    Invoke-GridDeltaPython -c 'import deltalake, pyarrow; print(deltalake.__version__, pyarrow.__version__)'
    Invoke-GridDeltaPython -m unittest -v test_lakehouse
    'Native Delta tests passed' | Add-Content -Encoding utf8 -LiteralPath $report
    $steps = @('load')
    if ((Test-Path warehouse\docker-review\data.js) -and (Test-Path warehouse\docker-review\history.js)) {
        $steps += 'sync'
    }
    foreach ($step in ($steps + @('history', 'demo'))) {
        $result = Invoke-GridDeltaPython lakehouse.py $step
        Write-Host $step
        $result | Out-Host
        $step, ($result -join " ") | Add-Content -Encoding utf8 -LiteralPath $report
    }
    'STATUS: VERIFIED' | Add-Content -Encoding utf8 -LiteralPath $report
    Write-Host 'STATUS: VERIFIED'
}
catch {
    "STATUS: REVIEW - $($_.Exception.Message)" | Add-Content -Encoding utf8 -LiteralPath $report
    throw
}
finally {
    Write-Host "Report: $report"
    Pop-Location
}
