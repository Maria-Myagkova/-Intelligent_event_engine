$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$processFile = Join-Path $taskRoot 'data\local-processes.json'
if (-not (Test-Path -LiteralPath $processFile)) { Write-Host 'No recorded local processes'; exit }
$records = Get-Content -Raw -LiteralPath $processFile | ConvertFrom-Json
foreach ($record in $records) {
    $process = Get-Process -Id $record.Id -ErrorAction SilentlyContinue
    if ($process -and $process.StartTime.ToUniversalTime().Ticks -eq ([datetime]$record.StartedAt).ToUniversalTime().Ticks) {
        # Only the exact process recorded by start-local, including its child process tree.
        taskkill /PID $record.Id /T /F | Out-Null
    }
}
Remove-Item -LiteralPath $processFile
Write-Host 'Local API, worker, ingestion and frontend stopped. PostgreSQL data and container retained.'
