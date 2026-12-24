# Exercise the Windows upgrade script with stubbed commands and an isolated .env.
$ErrorActionPreference = 'Stop'
$folder = Join-Path (Join-Path $PSScriptRoot 'warehouse') ("grid-test-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $folder | Out-Null
$scriptPath = Join-Path $folder 'upgrade.ps1'
$state = @{ image = $true; compatible = $true; builds = 0; cached = $false; starts = 0 }

function docker {
    $global:LASTEXITCODE = 0
    $line = $args -join ' '
    if ($args[0] -eq 'info') { return 'test-engine' }
    if ($args[0] -eq 'image') {
        if ($state.image) { return 'localimage' }
        return
    }
    if ($args[0] -eq 'run') {
        if ($line -notmatch '--pull=never --network none') { throw 'Expected an isolated runtime check' }
        $args[-1] | python -c "import ast,sys; ast.parse(sys.stdin.read())"
        if ($LASTEXITCODE -ne 0) { throw 'Invalid Python runtime check' }
        if (!$state.compatible) { $global:LASTEXITCODE = 1 }
    }
    if ($line -match 'build pipeline') {
        $state.builds++
        if ($state.builds -lt 3 -or $state.fail) { $global:LASTEXITCODE = 1 }
    }
    if ($line -match 'up -d') { $state.starts++ }
    if ($line -match 'up -d --no-build') { $state.cached = $line -match 'compose.cached.yaml' }
    if ($line -match 'select periods, matched') { return '48|44|2' }
    if ($line -match 'airflow users list') { return '[{"username":"gridviewer"}]' }
}
function Invoke-RestMethod { return @{scheduler=@{status='healthy'};metadatabase=@{status='healthy'}} }
function Start-Sleep {}

try {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'upgrade.ps1') -Destination $scriptPath
    & $scriptPath *> $null
    if (!$state.cached -or $state.builds -ne 0) { throw 'Compatible runtime was not reused' }
    $state.image = $false
    & $scriptPath *> $null
    if ($state.cached -or $state.builds -ne 3) { throw 'Unexpected build retry behaviour' }
    $state.image = $true
    $state.compatible = $false
    $state.fail = $true
    $state.builds = 0
    $state.starts = 0
    try {
        & $scriptPath *> $null
        throw 'Expected failed build'
    } catch {
        if ($_.Exception.Message -notlike 'Pipeline build failed after three attempts*') { throw }
    }
    if ($state.builds -ne 3 -or $state.starts -ne 0) { throw 'Failed build did not stop safely' }
    Write-Host 'PASS: cached startup, build retries and incompatible runtime failure'
} finally {
    foreach ($name in @('upgrade.ps1', '.env')) {
        $file = Join-Path $folder $name
        if (Test-Path -LiteralPath $file) { Remove-Item -Force -LiteralPath $file }
    }
    Remove-Item -LiteralPath $folder
}
