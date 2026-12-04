param([switch]$SkipInstall)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $taskRoot
$processFile = Join-Path $taskRoot 'data\local-processes.json'
if (Test-Path -LiteralPath $processFile) {
    $alive = @(Get-Content -Raw -LiteralPath $processFile | ConvertFrom-Json | Where-Object {
        $existing = Get-Process -Id $_.Id -ErrorAction SilentlyContinue
        $existing -and $existing.StartTime.ToUniversalTime().Ticks -eq ([datetime]$_.StartedAt).ToUniversalTime().Ticks
    })
    if ($alive.Count) { throw 'Project processes are already running. Run scripts/stop-local.ps1 to restart.' }
    Remove-Item -LiteralPath $processFile
}
foreach ($portNumber in @(8000, 5173)) {
    if (Get-NetTCPConnection -LocalPort $portNumber -State Listen -ErrorAction SilentlyContinue) {
        throw "Port $portNumber is already in use. Stop that server before starting this project."
    }
}
if (-not (Test-Path '.env')) { Copy-Item '.env.example' '.env' }
if (-not (Test-Path '.venv\Scripts\python.exe')) { py -3.12 -m venv .venv }
if (-not $SkipInstall) {
    & '.\.venv\Scripts\python.exe' -m pip install -r backend/requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed' }
    Push-Location frontend
    try { npm ci; if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed' } }
    finally { Pop-Location }
}
docker compose up -d --wait db
if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop first' }
$env:PYTHONPATH = Join-Path $taskRoot 'backend'
& '.\.venv\Scripts\alembic.exe' -c backend/alembic.ini upgrade head
if ($LASTEXITCODE -ne 0) { throw 'Database migration failed; wait until PostgreSQL is ready and run again' }
$apiProcess = Start-Process -FilePath (Join-Path $taskRoot '.venv\Scripts\python.exe') -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000' -WorkingDirectory $taskRoot -WindowStyle Hidden -RedirectStandardOutput 'api.log' -RedirectStandardError 'api-error.log' -PassThru
$workerProcess = Start-Process -FilePath (Join-Path $taskRoot '.venv\Scripts\python.exe') -ArgumentList '-m','app.worker' -WorkingDirectory $taskRoot -WindowStyle Hidden -RedirectStandardOutput 'worker.log' -RedirectStandardError 'worker-error.log' -PassThru
$ingestionProcess = Start-Process -FilePath (Join-Path $taskRoot '.venv\Scripts\python.exe') -ArgumentList '-m','app.ingestion.runner' -WorkingDirectory $taskRoot -WindowStyle Hidden -RedirectStandardOutput 'ingestion.log' -RedirectStandardError 'ingestion-error.log' -PassThru
$frontendProcess = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c','npm run dev' -WorkingDirectory (Join-Path $taskRoot 'frontend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $taskRoot 'frontend.log') -RedirectStandardError (Join-Path $taskRoot 'frontend-error.log') -PassThru
New-Item -ItemType Directory -Force data | Out-Null
@($apiProcess, $workerProcess, $ingestionProcess, $frontendProcess) | ForEach-Object { @{ Id = $_.Id; StartedAt = $_.StartTime.ToUniversalTime().ToString('o') } } | ConvertTo-Json | Set-Content -LiteralPath $processFile
$servicesReady = $false
for ($attemptNumber = 0; $attemptNumber -lt 15; $attemptNumber++) {
    try {
        $apiReady = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/ready' -TimeoutSec 1
        $uiReady = Invoke-WebRequest -Uri 'http://127.0.0.1:5173' -UseBasicParsing -TimeoutSec 1
        if ($apiReady.status -eq 'ready' -and $uiReady.StatusCode -eq 200) { $servicesReady = $true; break }
    } catch { Start-Sleep -Milliseconds 500 }
}
if (-not $servicesReady) { throw 'Startup did not complete. Check api-error.log / frontend-error.log, then run stop-local.ps1.' }
Write-Host 'UI: http://127.0.0.1:5173 | OpenAPI: http://127.0.0.1:8000/docs'
Write-Host 'Logs: api*.log, worker*.log, ingestion*.log, frontend*.log. Stop: .\scripts\stop-local.ps1'
