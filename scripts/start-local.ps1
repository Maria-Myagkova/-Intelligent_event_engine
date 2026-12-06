param([switch]$SkipInstall, [switch]$Offline)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $taskRoot
$taskPython = Join-Path $taskRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw 'Не удалось создать окружение Python' }
}
$scoringBundle = Join-Path $taskRoot 'data\compact-signals'
& $taskPython scripts/prepare_scoring.py --out $scoringBundle
if ($LASTEXITCODE) { throw 'Не удалось подготовить пакет скоринга' }
if (-not $SkipInstall) {
    & $taskPython -m pip install -r backend/requirements.txt -r (Join-Path $scoringBundle 'requirements.txt')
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
$env:RADAR_SCORING_DIR = $scoringBundle
$runtimeData = if ($env:MVP_DATA_DIR) { $env:MVP_DATA_DIR } else { Join-Path $taskRoot 'data\mvp' }
if (-not $env:RADAR_TRIGGER_REGISTRY) {
    $env:RADAR_TRIGGER_REGISTRY = Join-Path $runtimeData 'manual_triggers.json'
}
$env:PYTHONPATH = $scoringBundle
$taskDotEnv = Join-Path $taskRoot '.env'
if (Test-Path -LiteralPath $taskDotEnv) {
    Get-Content -LiteralPath $taskDotEnv | ForEach-Object {
        if ($_ -match '^\s*(MVP_TELEGRAM_PUBLIC_CHANNELS|LLM_API_KEY|LLM_BASE_URL|LLM_MODEL|RADAR_ADMIN_KEY|RADAR_SECURE_COOKIE)=(.*)$') {
            $settingName = $Matches[1]
            if (-not [Environment]::GetEnvironmentVariable($settingName, 'Process')) {
                [Environment]::SetEnvironmentVariable($settingName, $Matches[2].Trim().Trim('"').Trim("'"), 'Process')
            }
        }
    }
}
Write-Host 'ПСБ Радар: http://127.0.0.1:8765. Для остановки нажмите Ctrl+C.'
& $taskPython -m uvicorn backend.mvp.main:app --host 127.0.0.1 --port 8765
exit $LASTEXITCODE
