param([switch]$Rebuild)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$composeFiles = @('-f', 'compose.yaml')
function Invoke-GridCompose {
    & docker compose @composeFiles @args
    if ($LASTEXITCODE -ne 0) { throw "Compose failed during $($args[0])" }
}
function Test-GridRuntime {
    $image = & docker image ls --quiet irish-grid-pipeline:latest
    if ($LASTEXITCODE -ne 0 -or !$image) { return $false }
    Write-Host 'Checking the local pipeline runtime without downloading images...'
    $probe = @'
import os, subprocess, sys
from importlib.metadata import version
import psycopg2
assert version('apache-airflow') == '2.11.0'
assert sys.version_info[:2] == (3, 11)
assert os.access(os.environ['JAVA_HOME'] + '/bin/java', os.X_OK)
assert os.access('/opt/grid/runtime/bin/dbt', os.X_OK)
subprocess.run(['/opt/grid/runtime/bin/python', '-c',
    'import pyspark, dbt.adapters.postgres, psycopg2, dateutil.easter'], check=True)
'@
    & docker run --rm --pull=never --network none --entrypoint python irish-grid-pipeline:latest -c $probe | Out-Host
    return ($LASTEXITCODE -eq 0)
}
function Build-GridPipeline {
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        & docker compose @composeFiles build pipeline
        if ($LASTEXITCODE -eq 0) { return }
        if ($attempt -lt 3) {
            Write-Host "Build attempt $attempt failed. Retrying in $($attempt * 10) seconds."
            Start-Sleep -Seconds ($attempt * 10)
        }
    }
    throw 'Pipeline build failed after three attempts. No database or scheduler was stopped.'
}
try {
    & docker info --format '{{.ServerVersion}}'
    if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop and wait for the Linux engine.' }
    if (!(Test-Path .env)) {
        "GRID_PASSWORD=$([guid]::NewGuid().ToString('N'))" | Set-Content -Encoding ascii .env
    }
    if (!(Select-String -Quiet -Path .env -Pattern '^AIRFLOW_META_PASSWORD=')) {
        $existing = Invoke-GridCompose ps --all --quiet airflow-db
        if (!$existing) {
            Add-Content -Encoding ascii -Path .env -Value "`nAIRFLOW_META_PASSWORD=$([guid]::NewGuid().ToString('N'))"
        }
    }
    Invoke-GridCompose config --quiet
    if (!$Rebuild -and (Test-GridRuntime)) {
        $composeFiles += @('-f', 'compose.cached.yaml')
        Invoke-GridCompose config --quiet
        Write-Host 'Using the local pipeline image and read-only project files.'
    } else {
        Build-GridPipeline
    }
    Invoke-GridCompose up -d --wait --wait-timeout 120 postgres airflow-db
    Invoke-GridCompose stop -t 120 monitor pipeline
    Invoke-GridCompose run --rm pipeline bash /opt/grid/run.sh demo
    $totals = Invoke-GridCompose exec -T postgres psql -U grid -d grid -Atc "select periods, matched, empty_reports from analytics.daily_market where dataset='Sample'"
    if ($totals -ne '48|44|2') { throw "Unexpected sample result $totals" }
    Invoke-GridCompose up -d --no-build --wait --wait-timeout 300 monitor
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:18080/health' -TimeoutSec 20
    if ($health.scheduler.status -ne 'healthy' -or $health.metadatabase.status -ne 'healthy') {
        throw 'Check docker compose logs --tail 60 pipeline monitor'
    }
    $users = Invoke-GridCompose exec -T monitor airflow users list --output json
    if (($users -join ' ') -notmatch '"username"\s*:\s*"gridviewer"') {
        Write-Host 'Choose a local password for the read-only Airflow account gridviewer.'
        Invoke-GridCompose exec monitor airflow users create --username gridviewer --firstname Grid --lastname Viewer --role Viewer --email gridviewer@localhost.invalid
    }
    Invoke-GridCompose exec -T postgres psql -U grid -d grid -c "select dataset, delivery_day, periods, matched, empty_reports from analytics.daily_market order by delivery_day desc limit 7"
    Write-Host 'Verified sample, scheduler and metadata. Open http://127.0.0.1:18080 and sign in as gridviewer.'
}
finally {
    Pop-Location
}
