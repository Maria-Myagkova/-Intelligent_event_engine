param([switch]$SkipInstall, [switch]$Offline)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $taskRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw 'Не удалось создать окружение Python' }
}
if (-not $SkipInstall) {
    & $taskPython -m pip install -r backend/requirements.txt
    if ($LASTEXITCODE) { throw 'Не удалось установить зависимости Python' }
}
Push-Location frontend
try {
    if (-not $SkipInstall) {
        npm ci
        if ($LASTEXITCODE) { throw 'Не удалось установить зависимости фронта' }
    }
    npm run build
    if ($LASTEXITCODE) { throw 'Не удалось собрать фронт' }
} finally { Pop-Location }
if ($Offline) { $env:MVP_LIVE = '0' } else { $env:MVP_LIVE = '1' }
Write-Host 'ПСБ Радар: http://127.0.0.1:8765. Для остановки нажмите Ctrl+C.'
& $taskPython -m uvicorn backend.mvp.main:app --host 127.0.0.1 --port 8765
exit $LASTEXITCODE
