# Starts the Fleet Dashboard backend, which also serves the built frontend.
# Usage: .\start.ps1 [-Port 8080] [-HostAddress 0.0.0.0]
param(
    [int]$Port = 8080,
    [string]$HostAddress = "0.0.0.0"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
$frontendDist = Join-Path $root "frontend\dist"

if (-not (Test-Path $python)) {
    throw "Python venv not found at backend\.venv. See README.md setup steps."
}
if (-not (Test-Path $frontendDist)) {
    Write-Warning "frontend\dist not found. Run 'npm install; npm run build' in frontend\ so the dashboard UI is served."
}

Set-Location (Join-Path $root "backend")
Write-Host "Starting Fleet Dashboard on http://${HostAddress}:$Port" -ForegroundColor Cyan
& $python -m uvicorn app.main:app --host $HostAddress --port $Port
