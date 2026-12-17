# Fleet Dashboard sshd watchdog.
#
# Windows Server OpenSSH can accept TCP connections while the SSH banner never
# arrives; the port looks open, so a bare TCP check reports the station healthy
# while every SSH-based feature (exec, screen, inventory) fails. This script
# probes for the banner and restarts sshd when it is genuinely unresponsive.
#
# Install (elevated, once per station):
#   .\sshd-watchdog.ps1
#   .\sshd-watchdog.ps1 -IntervalMinutes 10 -MaxRestarts 2
#   .\sshd-watchdog.ps1 -Uninstall
#
# The installer only registers a scheduled task; it deliberately does NOT probe
# or restart sshd inline, because restarting sshd would drop the very SSH
# session the installer is usually running in. The first check happens when the
# task fires.
#
# Behaviour:
#   * every -IntervalMinutes, connect to 127.0.0.1:22 and require an "SSH-"
#     banner within 3 seconds (a TCP handshake alone is not enough);
#   * -RequiredFailures consecutive failures (2, i.e. ~10 minutes) trigger a
#     restart of the sshd service;
#   * at most -MaxRestarts restarts per -WindowMinutes, then it backs off and
#     keeps logging instead of thrashing the service;
#   * it never reboots the machine.
#
# Log:   C:\ProgramData\FleetDashboard\sshd-watchdog.log
# State: C:\ProgramData\FleetDashboard\sshd-watchdog.state

[CmdletBinding()]
param(
    [switch]$Check,
    [switch]$Uninstall,
    [switch]$KeepFiles,
    [switch]$NoRestart,
    [int]$Port = 22,
    [string]$ProbeHost = "127.0.0.1",
    [string]$StateDir = (Join-Path $env:ProgramData "FleetDashboard"),
    [int]$IntervalMinutes = 5,
    [int]$RequiredFailures = 2,
    [int]$MaxRestarts = 3,
    [int]$WindowMinutes = 30,
    [int]$ConnectTimeoutMs = 3000,
    [int]$BannerTimeoutMs = 3000
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Captured at script scope; inside a function $MyInvocation points at the function.
$ScriptSelfPath = $MyInvocation.MyCommand.Path
$TaskName = "Fleet SSHD Watchdog"
$LogPath = Join-Path $StateDir "sshd-watchdog.log"
$StatePath = Join-Path $StateDir "sshd-watchdog.state"
$InstalledScript = Join-Path $StateDir "sshd-watchdog.ps1"
$MaxLogBytes = 1MB

function Write-WatchdogLog {
    param([string]$Message)
    try {
        if (-not (Test-Path -LiteralPath $StateDir)) {
            New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
        }
        if ((Test-Path -LiteralPath $LogPath) -and
            (Get-Item -LiteralPath $LogPath).Length -gt $MaxLogBytes) {
            Move-Item -LiteralPath $LogPath -Destination "$LogPath.1" -Force
        }
        $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
        Add-Content -LiteralPath $LogPath -Value $line -Encoding ASCII
    } catch {
        # A logging failure must never break the watchdog.
    }
}

function New-WatchdogState {
    return [pscustomobject]@{
        Failures = 0
        Restarts = @()
        LastProbeUtc = ""
        LastResult = ""
    }
}

function Get-StateValue {
    param($Object, [string]$Name, $Default)
    if ($null -eq $Object) {
        return $Default
    }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property -or $null -eq $property.Value) {
        return $Default
    }
    return $property.Value
}

function Read-WatchdogState {
    if (-not (Test-Path -LiteralPath $StatePath)) {
        return New-WatchdogState
    }
    try {
        $raw = Get-Content -LiteralPath $StatePath -Raw
        if (-not $raw) {
            return New-WatchdogState
        }
        $parsed = $raw | ConvertFrom-Json
        $state = New-WatchdogState
        $state.Failures = [int](Get-StateValue $parsed "Failures" 0)
        $restarts = @(Get-StateValue $parsed "Restarts" @())
        $state.Restarts = @($restarts | Where-Object { $_ })
        $state.LastProbeUtc = [string](Get-StateValue $parsed "LastProbeUtc" "")
        $state.LastResult = [string](Get-StateValue $parsed "LastResult" "")
        return $state
    } catch {
        Write-WatchdogLog "state file was unreadable; starting fresh ($($_.Exception.Message))"
        return New-WatchdogState
    }
}

function Save-WatchdogState {
    param($State)
    try {
        if (-not (Test-Path -LiteralPath $StateDir)) {
            New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
        }
        $State.LastProbeUtc = (Get-Date).ToUniversalTime().ToString("o")
        $State | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $StatePath -Encoding ASCII
    } catch {
        Write-WatchdogLog "could not write state file: $($_.Exception.Message)"
    }
}

function Test-SshdBanner {
    <# Returns @{ Ok = $true } or @{ Ok = $false; Detail = "..." }. #>
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $connect = $client.BeginConnect($ProbeHost, $Port, $null, $null)
        if (-not $connect.AsyncWaitHandle.WaitOne($ConnectTimeoutMs)) {
            return [pscustomobject]@{ Ok = $false; Detail = "TCP connect timed out after $ConnectTimeoutMs ms" }
        }
        $client.EndConnect($connect)
        $stream = $client.GetStream()
        $stream.ReadTimeout = $BannerTimeoutMs
        $buffer = New-Object byte[] 64
        $read = $stream.Read($buffer, 0, $buffer.Length)
        if ($read -le 0) {
            return [pscustomobject]@{ Ok = $false; Detail = "connection closed before the banner" }
        }
        $text = [System.Text.Encoding]::ASCII.GetString($buffer, 0, $read)
        if ($text.StartsWith("SSH-")) {
            return [pscustomobject]@{ Ok = $true; Detail = $text.TrimEnd() }
        }
        return [pscustomobject]@{ Ok = $false; Detail = "unexpected banner: $text" }
    } catch {
        return [pscustomobject]@{ Ok = $false; Detail = $_.Exception.Message }
    } finally {
        try { $client.Close() } catch { }
    }
}

function Get-RecentRestarts {
    param($State)
    $cutoff = (Get-Date).ToUniversalTime().AddMinutes(-1 * $WindowMinutes)
    $recent = @()
    foreach ($stamp in @($State.Restarts)) {
        $parsed = [datetime]::MinValue
        if ([datetime]::TryParse([string]$stamp, [ref]$parsed)) {
            if ($parsed.ToUniversalTime() -gt $cutoff) {
                $recent += $parsed.ToUniversalTime()
            }
        }
    }
    return ,$recent
}

function Invoke-WatchdogCheck {
    $state = Read-WatchdogState
    $probe = Test-SshdBanner
    $service = Get-Service -Name sshd -ErrorAction SilentlyContinue

    if ($probe.Ok) {
        if ($state.Failures -gt 0) {
            Write-WatchdogLog "sshd answers again after $($state.Failures) failed probe(s)"
        }
        $state.Failures = 0
        $state.LastResult = "healthy"
        Save-WatchdogState $state
        return 0
    }

    $state.Failures = [int]$state.Failures + 1
    $serviceState = "missing"
    if ($service) {
        $serviceState = [string]$service.Status
    }
    Write-WatchdogLog ("probe {0}:{1} failed ({2}/{3}), sshd service {4}: {5}" -f
        $ProbeHost, $Port, $state.Failures, $RequiredFailures, $serviceState, $probe.Detail)
    $state.LastResult = "probe failed: $($probe.Detail)"

    if ($state.Failures -lt $RequiredFailures) {
        Save-WatchdogState $state
        return 0
    }

    $recent = Get-RecentRestarts $state
    if ($recent.Count -ge $MaxRestarts) {
        Write-WatchdogLog ("restart budget exhausted ({0} restart(s) in the last {1} min); " +
            "leaving sshd alone until the window clears") -f $recent.Count, $WindowMinutes
        $state.LastResult = "backing off after $($recent.Count) restart(s)"
        Save-WatchdogState $state
        return 0
    }

    if ($NoRestart) {
        Write-WatchdogLog ("would restart sshd now (-NoRestart); {0} consecutive probe failure(s)" -f
            $state.Failures)
        $state.LastResult = "would restart sshd (dry run)"
        Save-WatchdogState $state
        return 0
    }

    if (-not $service) {
        Write-WatchdogLog "sshd service is not present; nothing to restart"
        $state.LastResult = "sshd service missing"
        Save-WatchdogState $state
        return 0
    }

    try {
        Write-WatchdogLog ("restarting sshd (service was {0}, probe failures {1})" -f
            $service.Status, $state.Failures)
        Restart-Service -Name sshd -Force -ErrorAction Stop
        try {
            $service.WaitForStatus("Running", (New-TimeSpan -Seconds 20))
        } catch {
            Write-WatchdogLog "sshd did not report Running within 20 s"
        }
        Start-Sleep -Seconds 2
        $after = Test-SshdBanner
        $state.Restarts = @(@($state.Restarts) + @((Get-Date).ToUniversalTime().ToString("o")))
        if ($after.Ok) {
            Write-WatchdogLog "sshd recovered after the restart"
            $state.Failures = 0
            $state.LastResult = "recovered after restart"
        } else {
            Write-WatchdogLog "sshd still unhealthy after the restart: $($after.Detail)"
            $state.LastResult = "still unhealthy after restart: $($after.Detail)"
        }
    } catch {
        # Count the attempt so a failing restart cannot loop forever.
        $state.Restarts = @(@($state.Restarts) + @((Get-Date).ToUniversalTime().ToString("o")))
        Write-WatchdogLog "sshd restart failed: $($_.Exception.Message)"
        $state.LastResult = "restart failed: $($_.Exception.Message)"
    }

    Save-WatchdogState $state
    return 0
}

function Install-Watchdog {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Run this script from an elevated (Administrator) PowerShell window."
    }

    if (-not (Test-Path -LiteralPath $StateDir)) {
        New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    }

    $sourcePath = $ScriptSelfPath
    if (-not $sourcePath) {
        throw "Could not determine this script's path; copy it to a file and rerun."
    }
    if (-not ($sourcePath -ieq $InstalledScript)) {
        Copy-Item -LiteralPath $sourcePath -Destination $InstalledScript -Force
    }

    $action = New-ScheduledTaskAction `
        -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -Argument ("-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"{0}`" -Check" -f $InstalledScript)

    $startup = New-ScheduledTaskTrigger -AtStartup
    # A repetition attached to an AtStartup trigger often leaves NextRunTime blank
    # (the task only runs at boot). Anchor a second, time-based trigger instead.
    $repeater = New-ScheduledTaskTrigger -Once `
        -At ((Get-Date).AddMinutes(1)) `
        -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
        -RepetitionDuration (New-TimeSpan -Days 3650)
    $triggers = @($startup, $repeater)

    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
        -Hidden `
        -RestartCount 2 `
        -RestartInterval (New-TimeSpan -Minutes 1)

    $taskPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest

    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $action `
        -Trigger $triggers `
        -Settings $settings `
        -Principal $taskPrincipal `
        -Description "Restarts sshd when it accepts TCP but never sends an SSH banner." `
        -Force | Out-Null

    if (-not (Test-Path -LiteralPath $StatePath)) {
        Save-WatchdogState (New-WatchdogState)
    }

    Write-WatchdogLog ("installed: interval {0} min, {1} consecutive failures, max {2} restarts per {3} min" -f
        $IntervalMinutes, $RequiredFailures, $MaxRestarts, $WindowMinutes)

    Write-Host "Fleet SSHD Watchdog installed." -ForegroundColor Green
    Write-Host ("  Task    : {0} (SYSTEM, every {1} min, plus at startup)" -f $TaskName, $IntervalMinutes)
    Write-Host ("  Script  : {0}" -f $InstalledScript)
    Write-Host ("  Log     : {0}" -f $LogPath)
    Write-Host "  The first check runs when the task fires; no probe was made now on purpose." -ForegroundColor DarkGray
    return 0
}

function Uninstall-Watchdog {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-WatchdogLog "uninstalled (task removed)"
    if (-not $KeepFiles) {
        foreach ($path in @($StatePath)) {
            if (Test-Path -LiteralPath $path) {
                Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
            }
        }
    }
    Write-Host "Fleet SSHD Watchdog removed." -ForegroundColor Green
    if ($KeepFiles) {
        Write-Host ("  Logs kept at {0}" -f $StateDir) -ForegroundColor DarkGray
    }
    return 0
}

if ($Uninstall) {
    exit (Uninstall-Watchdog)
}
if ($Check) {
    exit (Invoke-WatchdogCheck)
}
exit (Install-Watchdog)
