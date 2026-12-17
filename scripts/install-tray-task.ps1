param(
    [switch]$NoStart
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
$pythonw = Join-Path $root "backend\.venv\Scripts\pythonw.exe"
$tray = Join-Path $root "tray\fleet_tray.py"
$requirements = Join-Path $root "tray\requirements.txt"
$taskName = "Fleet Dashboard Tray"

if (-not (Test-Path -LiteralPath $python)) {
    throw "Backend virtual environment not found at $python"
}
if (-not (Test-Path -LiteralPath $pythonw)) {
    throw "pythonw.exe not found at $pythonw"
}
if (-not (Test-Path -LiteralPath $tray)) {
    throw "Tray application not found at $tray"
}

& $python -c "import pystray, PIL" 2>$null
if ($LASTEXITCODE -ne 0) {
    & $python -m pip install -r $requirements
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install tray dependencies"
    }
}

$userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$tray`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $userId
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -DontStopOnIdleEnd `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

Register-ScheduledTask `
    -TaskName $taskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description "Fleet Dashboard tray icon, status counts, and dashboard service controls." `
    -Force | Out-Null

Write-Output "Registered scheduled task '$taskName' for $userId."

if (-not $NoStart) {
    Start-ScheduledTask -TaskName $taskName
    Write-Output "Started '$taskName'."
}
