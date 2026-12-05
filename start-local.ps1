$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
try {
    $null = Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/health' -UseBasicParsing -TimeoutSec 2
} catch {
    Start-Process -FilePath (Join-Path $projectRoot '.venv-lora\Scripts\python.exe') -ArgumentList '-m','uvicorn','backend.main:app','--host','127.0.0.1','--port','8765' -WorkingDirectory $projectRoot -WindowStyle Hidden
}
Push-Location (Join-Path $projectRoot 'frontend')
try { npm.cmd start } finally { Pop-Location }
