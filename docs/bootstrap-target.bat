@echo off
rem Self-contained launcher for the Fleet Dashboard Windows target bootstrap.
rem Double-click it or right-click "Run as administrator"; it elevates itself.
setlocal
set "SELF=%~f0"
set "ARGS=%*"

fltmc >nul 2>&1
if %errorlevel% neq 0 goto :elevate
goto :run

:elevate
echo Requesting administrator privileges...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Start-Process -FilePath $env:SELF -ArgumentList $env:ARGS -Verb RunAs -PassThru; if ($p) { $p.WaitForExit(); exit $p.ExitCode } else { exit 1 }"
exit /b %errorlevel%

:run
set "TMP_PS=%TEMP%\fleet-bootstrap-%RANDOM%%RANDOM%.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$src = Get-Content -LiteralPath $env:SELF -Raw; $marker = '#:PS1' + '_BEGIN'; $i = $src.IndexOf($marker); if ($i -lt 0) { Write-Error 'embedded PowerShell not found'; exit 2 }; $code = $src.Substring($i + $marker.Length); Set-Content -LiteralPath $env:TMP_PS -Value $code -Encoding UTF8"
if errorlevel 1 goto :failed

powershell -NoProfile -ExecutionPolicy Bypass -File "%TMP_PS%" %*
set "RC=%errorlevel%"
del "%TMP_PS%" >nul 2>&1

echo.
if "%RC%"=="0" (
    echo Bootstrap finished.
) else (
    echo Bootstrap failed with exit code %RC%.
)
pause
exit /b %RC%

:failed
echo Could not unpack the embedded PowerShell script.
pause
exit /b 2

#:PS1_BEGIN
# One-time Windows 11 Pro target bootstrap for the Fleet Dashboard.
#
# Run this ON each target machine in an elevated PowerShell window, for example:
#   .\bootstrap-target.ps1                       (pins the current IP as static)
#   .\bootstrap-target.ps1 -KeepDhcp             (leave networking alone)
#   .\bootstrap-target.ps1 -StaticIP 192.0.2.150 -Gateway 192.0.2.1
#   .\bootstrap-target.ps1 -UseDhcp -Yes         (revert to DHCP)
#   .\bootstrap-target.ps1 -SetNetworkPrivate
#   .\bootstrap-target.ps1 -CreateFleetAccount -FleetAccountName fleetadmin
#   .\bootstrap-target.ps1 -AuthorizedKey "ssh-ed25519 AAAA... fleet-dashboard"
#
# It enables OpenSSH Server, opens the firewall, sets PowerShell as the default
# shell, pins the current IP (unless -KeepDhcp), optionally installs a public key
# and/or a dedicated local admin, and prints the values to enter in the dashboard.

[CmdletBinding()]
param(
    [string]$AuthorizedKey = "",
    [switch]$UserAccount,
    [string]$OfflineSource = "",
    [switch]$SkipCapabilityInstall,
    [switch]$CreateFleetAccount,
    [string]$FleetAccountName = "fleetadmin",
    [System.Security.SecureString]$FleetAccountPassword,
    [switch]$SetNetworkPrivate,
    [string]$StaticIP = "",
    [int]$PrefixLength = 0,
    [string]$Gateway = "",
    [string]$DnsServers = "",
    [string]$InterfaceAlias = "",
    [switch]$KeepDhcp,
    [switch]$UseDhcp,
    [switch]$Yes
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$capabilityName = "OpenSSH.Server~~~~0.0.1.0"
$firewallRuleName = "OpenSSH-Server-In-TCP"
$sshPort = 22

$logDir = Join-Path $env:ProgramData "FleetDashboard"
$logPath = Join-Path $logDir ("bootstrap-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))

function Write-Step([string]$Message) {
    Write-Host ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Message) -ForegroundColor Cyan
}

function Write-Ok([string]$Message) {
    Write-Host ("  OK  {0}" -f $Message) -ForegroundColor Green
}

function Write-Warn([string]$Message) {
    Write-Host ("  !!  {0}" -f $Message) -ForegroundColor Yellow
}

function Test-Internet {
    param([int]$TimeoutMs = 3000)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect("www.microsoft.com", 443, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs)) {
            return $false
        }
        $client.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Test-SshdConfig([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    $passwordLine = Select-String -Path $Path -Pattern '^\s*PasswordAuthentication\s+(\S+)' |
        Select-Object -Last 1
    if ($passwordLine -and $passwordLine.Matches[0].Groups[1].Value -eq "no") {
        Write-Warn "PasswordAuthentication is disabled in sshd_config; enable it for password auth."
    }
    $pubkeyLine = Select-String -Path $Path -Pattern '^\s*PubkeyAuthentication\s+(\S+)' |
        Select-Object -Last 1
    if ($pubkeyLine -and $pubkeyLine.Matches[0].Groups[1].Value -eq "no") {
        Write-Warn "PubkeyAuthentication is disabled in sshd_config; enable it for key auth."
    }
}

function Test-IPv4Address([string]$Value) {
    $parsed = $null
    if (-not [System.Net.IPAddress]::TryParse($Value, [ref]$parsed)) {
        return $false
    }
    return $parsed.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork
}

function Test-SameSubnet([string]$A, [string]$B, [int]$Prefix) {
    $ab = [System.Net.IPAddress]::Parse($A).GetAddressBytes()
    $bb = [System.Net.IPAddress]::Parse($B).GetAddressBytes()
    $full = [int][math]::Floor($Prefix / 8)
    for ($i = 0; $i -lt $full; $i++) {
        if ($ab[$i] -ne $bb[$i]) {
            return $false
        }
    }
    $rem = $Prefix % 8
    if ($rem -gt 0) {
        $mask = (0xFF -shl (8 - $rem)) -band 0xFF
        if (($ab[$full] -band $mask) -ne ($bb[$full] -band $mask)) {
            return $false
        }
    }
    return $true
}

function Test-AddressInUse([string]$Value) {
    try {
        $ping = New-Object System.Net.NetworkInformation.Ping
        try {
            $reply = $ping.Send($Value, 800)
            return $reply.Status -eq [System.Net.NetworkInformation.IPStatus]::Success
        } finally {
            $ping.Dispose()
        }
    } catch {
        return $false
    }
}

function Get-ActiveAdapter {
    param([string]$Alias)
    if ($Alias) {
        $found = Get-NetAdapter -Name $Alias -ErrorAction SilentlyContinue
        if (-not $found) {
            throw "Network adapter '$Alias' was not found."
        }
        return $found
    }
    $routes = @(Get-NetRoute -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue |
        Where-Object { $_.NextHop -ne "0.0.0.0" } |
        Sort-Object RouteMetric)
    if ($routes.Count -eq 0) {
        $up = @(Get-NetAdapter | Where-Object { $_.Status -eq "Up" })
        if ($up.Count -eq 1) {
            return $up[0]
        }
        throw "No default route found. Pass -InterfaceAlias to choose the adapter."
    }
    $indices = @($routes | ForEach-Object { $_.InterfaceIndex } | Sort-Object -Unique)
    $candidate = Get-NetAdapter -InterfaceIndex $routes[0].InterfaceIndex -ErrorAction SilentlyContinue
    if (-not $candidate) {
        throw "Could not resolve the adapter for the default route."
    }
    if ($indices.Count -gt 1) {
        Write-Warn "Multiple adapters have default routes; using '$($candidate.Name)'. Override with -InterfaceAlias."
    }
    return $candidate
}

function Get-AdapterIPv4Config {
    param([int]$InterfaceIndex)
    $address = Get-NetIPAddress -InterfaceIndex $InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike "169.254.*" } |
        Select-Object -First 1
    $route = Get-NetRoute -InterfaceIndex $InterfaceIndex -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue |
        Select-Object -First 1
    $dns = @(Get-DnsClientServerAddress -InterfaceIndex $InterfaceIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty ServerAddresses)
    $ipAddress = $null
    $prefix = $null
    $gateway = $null
    if ($address) {
        $ipAddress = $address.IPAddress
        $prefix = $address.PrefixLength
    }
    if ($route) {
        $gateway = $route.NextHop
    }
    return [pscustomobject]@{
        IPAddress    = $ipAddress
        PrefixLength = $prefix
        Gateway      = $gateway
        DnsServers   = $dns
    }
}

function Set-StaticAddress {
    param(
        $Adapter,
        [string]$IPAddress,
        [int]$Prefix,
        [string]$Gateway,
        [string[]]$Dns
    )
    $index = $Adapter.ifIndex
    $current = Get-AdapterIPv4Config -InterfaceIndex $index

    $elsewhere = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -eq $IPAddress -and $_.InterfaceIndex -ne $index }
    if ($elsewhere) {
        throw "Address $IPAddress is already assigned to '$($elsewhere.InterfaceAlias)'."
    }

    # Pinging our own current address always succeeds, so only test remote use.
    $onThisAdapter = Get-NetIPAddress -InterfaceIndex $index -IPAddress $IPAddress -ErrorAction SilentlyContinue
    $conflict = $false
    if (-not $onThisAdapter) {
        $conflict = Test-AddressInUse -Value $IPAddress
    }

    Write-Host ("  Adapter : {0} (ifIndex {1})" -f $Adapter.Name, $index)
    Write-Host ("  Current : {0}/{1} gw {2}" -f $current.IPAddress, $current.PrefixLength, $current.Gateway)
    Write-Host ("  New     : {0}/{1} gw {2}" -f $IPAddress, $Prefix, $Gateway)
    Write-Host ("  DNS     : {0}" -f (($Dns -join ", ")))

    if (-not $Yes) {
        $answer = Read-Host "Apply this static IP? Type YES to continue"
        if ($answer -ne "YES") {
            throw "Canceled by user."
        }
    }
    if ($conflict) {
        Write-Warn "The address $IPAddress answers ping (possible conflict). Continuing anyway."
    }

    try {
        Set-NetIPInterface -InterfaceIndex $index -Dhcp Disabled -ErrorAction SilentlyContinue

        $existing = Get-NetIPAddress -InterfaceIndex $index -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object { $_.IPAddress -eq $IPAddress }
        if ($existing) {
            Set-NetIPAddress -InterfaceIndex $index -IPAddress $IPAddress -PrefixLength $Prefix -ErrorAction SilentlyContinue
        } else {
            New-NetIPAddress -InterfaceIndex $index -IPAddress $IPAddress -PrefixLength $Prefix -ErrorAction Stop | Out-Null
        }

        Get-NetIPAddress -InterfaceIndex $index -AddressFamily IPv4 |
            Where-Object { $_.IPAddress -ne $IPAddress -and $_.IPAddress -notlike "169.254.*" } |
            Remove-NetIPAddress -Confirm:$false -ErrorAction SilentlyContinue

        if ($Gateway) {
            # Disabling DHCP can drop the old default route, so check for it rather
            # than comparing with the pre-change gateway.
            $route = Get-NetRoute -InterfaceIndex $index -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if (-not $route -or $route.NextHop -ne $Gateway) {
                Remove-NetRoute -InterfaceIndex $index -DestinationPrefix "0.0.0.0/0" -Confirm:$false -ErrorAction SilentlyContinue
                New-NetRoute -InterfaceIndex $index -DestinationPrefix "0.0.0.0/0" -NextHop $Gateway -ErrorAction Stop | Out-Null
            }
        }

        if ($Dns -and $Dns.Count -gt 0) {
            Set-DnsClientServerAddress -InterfaceIndex $index -ServerAddresses $Dns -ErrorAction Stop
        }

        Set-NetConnectionProfile -InterfaceIndex $index -NetworkCategory Private -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500

        $applied = Get-NetIPAddress -InterfaceIndex $index -IPAddress $IPAddress -ErrorAction SilentlyContinue
        if (-not $applied -or $applied.PrefixLength -ne $Prefix) {
            throw "The static address did not apply correctly on '$($Adapter.Name)'."
        }
        Write-Ok "Static address applied"
    } catch {
        Write-Warn "Static IP failed: $($_.Exception.Message). Rolling back to DHCP."
        try {
            Set-NetIPInterface -InterfaceIndex $index -Dhcp Enabled -ErrorAction SilentlyContinue
            Get-NetIPAddress -InterfaceIndex $index -AddressFamily IPv4 |
                Where-Object { $_.IPAddress -notlike "169.254.*" } |
                Remove-NetIPAddress -Confirm:$false -ErrorAction SilentlyContinue
            Set-DnsClientServerAddress -InterfaceIndex $index -ResetServerAddresses -ErrorAction SilentlyContinue
        } catch {
            Write-Warn "Automatic rollback failed; re-enable DHCP by hand."
        }
        throw
    }

    return $conflict
}

function Set-DhcpAddress {
    param($Adapter)
    $index = $Adapter.ifIndex
    Write-Host ("  Adapter : {0} (ifIndex {1})" -f $Adapter.Name, $index)
    if (-not $Yes) {
        $answer = Read-Host "Revert '$($Adapter.Name)' to DHCP? Type YES to continue"
        if ($answer -ne "YES") {
            throw "Canceled by user."
        }
    }

    Set-NetIPInterface -InterfaceIndex $index -Dhcp Enabled -ErrorAction Stop
    Get-NetIPAddress -InterfaceIndex $index -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -notlike "169.254.*" } |
        Remove-NetIPAddress -Confirm:$false -ErrorAction SilentlyContinue
    Remove-NetRoute -InterfaceIndex $index -DestinationPrefix "0.0.0.0/0" -Confirm:$false -ErrorAction SilentlyContinue
    Set-DnsClientServerAddress -InterfaceIndex $index -ResetServerAddresses -ErrorAction SilentlyContinue

    $lease = $null
    $deadline = (Get-Date).AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 500
        $lease = Get-NetIPAddress -InterfaceIndex $index -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object { $_.PrefixOrigin -eq "Dhcp" -and $_.IPAddress -notlike "169.254.*" } |
            Select-Object -First 1
    } while (-not $lease -and (Get-Date) -lt $deadline)

    if (-not $lease) {
        Write-Warn "No DHCP lease yet; run 'ipconfig /renew' if the address does not return."
    } else {
        Write-Ok "DHCP lease acquired: $($lease.IPAddress)"
    }
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script from an elevated (Administrator) PowerShell window."
}
if ($UseDhcp -and ($StaticIP -or $PrefixLength -ne 0 -or $Gateway -or $DnsServers)) {
    throw "-UseDhcp cannot be combined with -StaticIP, -PrefixLength, -Gateway or -DnsServers."
}
if ($KeepDhcp -and ($StaticIP -or $PrefixLength -ne 0 -or $Gateway -or $DnsServers -or $UseDhcp)) {
    throw "-KeepDhcp cannot be combined with static options or -UseDhcp."
}

$transcriptStarted = $false
try {
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    Start-Transcript -Path $logPath -Append | Out-Null
    $transcriptStarted = $true
} catch {
    # A transcript is helpful but not required.
}

try {
    Write-Step "Fleet Dashboard target bootstrap"
    Write-Host "  Log file: $logPath"

    # 1. OpenSSH Server capability -------------------------------------------------
    Write-Step "Checking the OpenSSH Server capability"
    try {
        $capability = Get-WindowsCapability -Online -Name $capabilityName -ErrorAction Stop
    } catch {
        throw "Could not query Windows capabilities (DISM may be busy): $($_.Exception.Message)"
    }

    if ($capability.State -eq "Installed") {
        Write-Ok "OpenSSH Server is already installed"
    } elseif ($SkipCapabilityInstall) {
        Write-Warn "Capability not installed, but -SkipCapabilityInstall was set"
    } else {
        if ($OfflineSource) {
            if (-not (Test-Path -LiteralPath $OfflineSource)) {
                throw "Offline source not found: $OfflineSource"
            }
            Write-Step "Installing OpenSSH Server from offline source: $OfflineSource"
            Add-WindowsCapability -Online -Name $capabilityName -Source $OfflineSource -LimitAccess -ErrorAction Stop | Out-Null
        } else {
            if (Test-Internet) {
                Write-Ok "Internet connectivity detected"
            } else {
                Write-Warn "No internet connectivity detected. Windows Update is needed unless you pass -OfflineSource."
            }
            try {
                $wuauserv = Get-Service -Name wuauserv -ErrorAction Stop
                if ($wuauserv.Status -ne "Running") {
                    Start-Service -Name wuauserv -ErrorAction Stop
                }
            } catch {
                Write-Warn "Could not start the Windows Update service: $($_.Exception.Message)"
            }
            Write-Step "Installing OpenSSH Server from Windows Update (can take several minutes; progress may look stuck)"
            Add-WindowsCapability -Online -Name $capabilityName -ErrorAction Stop | Out-Null
        }

        $capability = Get-WindowsCapability -Online -Name $capabilityName -ErrorAction Stop
        if ($capability.State -ne "Installed") {
            throw "OpenSSH Server did not install (state: $($capability.State)). Try Settings > System > Optional features, or rerun with -OfflineSource."
        }
        Write-Ok "OpenSSH Server installed"
    }

    # 2. sshd service -------------------------------------------------------------
    Write-Step "Configuring the sshd service"
    $sshd = Get-Service -Name sshd -ErrorAction SilentlyContinue
    if (-not $sshd) {
        throw "The sshd service was not found. Install OpenSSH Server (Settings > System > Optional features > OpenSSH Server), then rerun this script."
    }
    Set-Service -Name sshd -StartupType Automatic
    Start-Service -Name sshd

    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Service -Name sshd).Status -ne "Running" -and (Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
    }
    $sshd = Get-Service -Name sshd
    if ($sshd.Status -ne "Running") {
        throw "sshd did not reach the Running state."
    }
    Write-Ok "sshd is running with Automatic startup"

    # 2b. sshd watchdog (self-healing) -------------------------------------------
    # OpenSSH can accept TCP while never sending a banner. Copy the watchdog next
    # to the bootstrap log, then register its scheduled task. The installer does
    # not probe now: restarting sshd would drop this session.
    Write-Step "Installing the sshd watchdog"
    $watchdogScript = Join-Path $logDir "sshd-watchdog.ps1"
    $watchdogSource = @'
#:WATCHDOG_BEGIN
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
#:WATCHDOG_END
'@
    Set-Content -LiteralPath $watchdogScript -Value $watchdogSource -Encoding ASCII
    & $watchdogScript
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "The sshd watchdog installer returned $LASTEXITCODE; SSH may stay unhealthy."
    } else {
        Write-Ok "sshd watchdog registered (Fleet SSHD Watchdog)"
    }

    # 3. Network profile (optional) ----------------------------------------------
    if ($SetNetworkPrivate) {
        Write-Step "Setting active network profiles to Private"
        $changed = 0
        Get-NetConnectionProfile |
            Where-Object { $_.NetworkCategory -eq "Public" -and $_.IPv4Connectivity -ne "Disconnected" } |
            ForEach-Object {
                try {
                    Set-NetConnectionProfile -InterfaceIndex $_.InterfaceIndex -NetworkCategory Private -ErrorAction Stop
                    Write-Ok "Set $($_.Name) to Private"
                    $changed++
                } catch {
                    Write-Warn "Could not set $($_.Name) to Private: $($_.Exception.Message)"
                }
            }
        if ($changed -eq 0) {
            Write-Ok "No active Public profiles needed changing"
        }
    }

    # 4. Firewall -----------------------------------------------------------------
    Write-Step "Configuring the firewall for TCP/$sshPort"
    $rule = Get-NetFirewallRule -Name $firewallRuleName -ErrorAction SilentlyContinue
    if ($rule) {
        Set-NetFirewallRule -Name $firewallRuleName -Enabled True -Action Allow -Direction Inbound -Profile Any
        Write-Ok "Existing rule enabled for TCP/$sshPort"
    } else {
        New-NetFirewallRule -Name $firewallRuleName `
            -DisplayName "OpenSSH Server (sshd)" `
            -Enabled True -Direction Inbound -Protocol TCP -Action Allow `
            -LocalPort $sshPort -Profile Any | Out-Null
        Write-Ok "Created inbound rule for TCP/$sshPort"
    }

    # 5. Default shell ------------------------------------------------------------
    Write-Step "Setting PowerShell as the default SSH shell"
    New-Item -Path "HKLM:\SOFTWARE\OpenSSH" -Force | Out-Null
    Set-ItemProperty -Path "HKLM:\SOFTWARE\OpenSSH" -Name DefaultShell `
        -Value "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    Write-Ok "Default shell set to PowerShell"

    # 6. Public key (optional) ----------------------------------------------------
    if ($AuthorizedKey) {
        Write-Step "Installing the SSH public key"
        $key = $AuthorizedKey.Trim()
        if ($key -notmatch '^(ssh-rsa|ssh-ed25519|ecdsa-sha2-|sk-ssh-|sk-ecdsa-)') {
            throw "AuthorizedKey does not look like an OpenSSH public key."
        }

        if ($UserAccount) {
            $keyDir = Join-Path $env:USERPROFILE ".ssh"
            New-Item -ItemType Directory -Force -Path $keyDir | Out-Null
            $keyFile = Join-Path $keyDir "authorized_keys"
            if (-not (Test-Path -LiteralPath $keyFile) -or
                -not (Select-String -Path $keyFile -SimpleMatch $key -Quiet -ErrorAction SilentlyContinue)) {
                Add-Content -Path $keyFile -Value $key -Encoding ASCII
            }
            icacls $keyFile /inheritance:r /grant "$($env:USERNAME):F" | Out-Null
            if ($LASTEXITCODE -ne 0) {
                throw "Failed to set ACLs on $keyFile"
            }
            Write-Ok "Key added for the current user ($keyFile)"
        } else {
            $keyDir = "C:\ProgramData\ssh"
            New-Item -ItemType Directory -Force -Path $keyDir | Out-Null
            $keyFile = Join-Path $keyDir "administrators_authorized_keys"
            if (-not (Test-Path -LiteralPath $keyFile) -or
                -not (Select-String -Path $keyFile -SimpleMatch $key -Quiet -ErrorAction SilentlyContinue)) {
                Add-Content -Path $keyFile -Value $key -Encoding ASCII
            }
            # Use well-known SIDs so this works on non-English Windows.
            icacls $keyFile /inheritance:r /grant "*S-1-5-32-544:F" /grant "*S-1-5-18:F" | Out-Null
            if ($LASTEXITCODE -ne 0) {
                throw "Failed to set ACLs on $keyFile"
            }
            Write-Ok "Key added to administrators_authorized_keys"
        }
    }

    # 7. Dedicated local admin (optional) -----------------------------------------
    $dashboardUser = $env:USERNAME
    $fleetAccountCreated = $false
    if ($CreateFleetAccount) {
        Write-Step "Ensuring local account '$FleetAccountName' is an administrator"
        $existing = Get-LocalUser -Name $FleetAccountName -ErrorAction SilentlyContinue
        if ($existing) {
            Write-Ok "Account already exists (password left unchanged)"
        } else {
            if (-not $FleetAccountPassword) {
                $FleetAccountPassword = Read-Host -AsSecureString "Password for local account '$FleetAccountName'"
            }
            New-LocalUser -Name $FleetAccountName `
                -Password $FleetAccountPassword `
                -PasswordNeverExpires `
                -AccountNeverExpires `
                -Description "Fleet Dashboard SSH account" | Out-Null
            Write-Ok "Created local account '$FleetAccountName'"
            $fleetAccountCreated = $true
        }

        $adminGroup = Get-LocalGroup -SID "S-1-5-32-544"
        $isMember = $false
        $members = Get-LocalGroupMember -Group $adminGroup.Name -ErrorAction SilentlyContinue
        if ($members) {
            foreach ($member in $members) {
                if ($member.Name -like "*\$FleetAccountName") {
                    $isMember = $true
                    break
                }
            }
        }
        if (-not $isMember) {
            Add-LocalGroupMember -Group $adminGroup.Name -Member $FleetAccountName
            Write-Ok "Added '$FleetAccountName' to $($adminGroup.Name)"
        } else {
            Write-Ok "'$FleetAccountName' is already in $($adminGroup.Name)"
        }
        $dashboardUser = $FleetAccountName
    }

    # 8. Network addressing (static by default, using current values) -------------
    Write-Step "Configuring network addressing"
    $ipMode = "DHCP (unchanged)"
    $netAdapterName = ""
    $netGateway = ""
    $netDns = @()
    $staticConflict = $false

    if ($KeepDhcp) {
        Write-Ok "Keeping the current DHCP configuration (-KeepDhcp)"
    } else {
        $netAdapter = Get-ActiveAdapter -Alias $InterfaceAlias
        $netAdapterName = $netAdapter.Name
        if ($UseDhcp) {
            Set-DhcpAddress -Adapter $netAdapter
            $ipMode = "DHCP"
        } else {
            $current = Get-AdapterIPv4Config -InterfaceIndex $netAdapter.ifIndex
            if (-not $StaticIP) {
                if (-not $current.IPAddress) {
                    throw "No current IPv4 address to use as a default; pass -StaticIP."
                }
                $StaticIP = [string]$current.IPAddress
            }
            if (-not (Test-IPv4Address $StaticIP)) {
                throw "Invalid -StaticIP address: $StaticIP"
            }
            if ($PrefixLength -eq 0) {
                if ($current.PrefixLength) {
                    $PrefixLength = [int]$current.PrefixLength
                } else {
                    $PrefixLength = 24
                }
            }
            if ($PrefixLength -lt 1 -or $PrefixLength -gt 32) {
                throw "-PrefixLength must be between 1 and 32."
            }
            if (-not $Gateway) {
                $Gateway = [string]$current.Gateway
            }
            $dns = @()
            if ($DnsServers) {
                $dns = @($DnsServers -split "[,; ]+" | Where-Object { $_ })
            } else {
                $dns = @($current.DnsServers)
            }
            if ($Gateway) {
                if (-not (Test-IPv4Address $Gateway)) {
                    throw "Invalid -Gateway address: $Gateway"
                }
                if (-not (Test-SameSubnet $StaticIP $Gateway $PrefixLength)) {
                    throw "Gateway $Gateway is not in the same subnet as $StaticIP/$PrefixLength."
                }
            }
            foreach ($server in $dns) {
                if (-not (Test-IPv4Address $server)) {
                    throw "Invalid DNS server: $server"
                }
            }
            $staticConflict = Set-StaticAddress -Adapter $netAdapter -IPAddress $StaticIP -Prefix $PrefixLength -Gateway $Gateway -Dns $dns
            $ipMode = "Static"
            $netGateway = $Gateway
            $netDns = $dns
        }
    }

    # 9. Config sanity + verification ---------------------------------------------
    Test-SshdConfig "C:\ProgramData\ssh\sshd_config"

    $listening = @(Get-NetTCPConnection -LocalPort $sshPort -State Listen -ErrorAction SilentlyContinue).Count -gt 0
    if (-not $listening) {
        Write-Warn "sshd is running but nothing is listening on TCP/$sshPort yet; wait a few seconds and check again."
    }

    $rule = Get-NetFirewallRule -Name $firewallRuleName -ErrorAction SilentlyContinue
    $ruleEnabled = $false
    if ($rule) {
        $ruleEnabled = ($rule.Enabled.ToString() -eq "True")
    }

    $stillPublic = @(Get-NetConnectionProfile |
        Where-Object { $_.NetworkCategory -eq "Public" -and $_.IPv4Connectivity -ne "Disconnected" })
    if ($stillPublic.Count -gt 0) {
        Write-Warn "A network profile is still Public; inbound may be restricted. Rerun with -SetNetworkPrivate or change it in Settings."
    }

    $computer = Get-CimInstance Win32_ComputerSystem
    $os = Get-CimInstance Win32_OperatingSystem
    $ipv4 = @(Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
        Select-Object -ExpandProperty IPAddress)
    $adapter = Get-NetAdapter | Where-Object { $_.Status -eq "Up" } | Select-Object -First 1
    $mac = ""
    if ($adapter) {
        $mac = $adapter.MacAddress
    }

    Write-Host ""
    Write-Host "Target ready. Enter these values in the Fleet Dashboard:" -ForegroundColor Green
    [pscustomobject]@{
        Hostname     = $env:COMPUTERNAME
        Address      = ($ipv4 -join ", ")
        Username     = $dashboardUser
        Port         = $sshPort
        Auth         = "Password (or SSH key if configured)"
        OS           = $os.Caption
        Domain       = $computer.Domain
        PartOfDomain = $computer.PartOfDomain
        IsAdmin      = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        MacAddress   = $mac
        Sshd         = $sshd.Status
        Listening    = $listening
        FirewallRule = $ruleEnabled
        IPConfig     = $ipMode
        Adapter      = $netAdapterName
        Gateway      = $netGateway
        DnsServers   = ($netDns -join ", ")
        IPConflict   = $staticConflict
        LogFile      = $logPath
    } | Format-List

    if ($staticConflict) {
        Write-Host "Warning: the static IP answered ping before it was applied; check for a conflict." -ForegroundColor Yellow
    }
    if ($fleetAccountCreated) {
        Write-Host "A dedicated account was created. Set its password in the dashboard; it is never printed here." -ForegroundColor Yellow
    }
    if ($AuthorizedKey -and -not $UserAccount) {
        Write-Host "Key auth uses administrators_authorized_keys because the account is an administrator." -ForegroundColor DarkGray
    }
    Write-Host ""
    Write-Host "From the dashboard PC, verify with: Test-NetConnection $($ipv4[0]) -Port $sshPort" -ForegroundColor DarkGray
    Write-Host "Log written to: $logPath" -ForegroundColor DarkGray
} catch {
    Write-Host ""
    Write-Host "FAILED: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "See the log for details: $logPath" -ForegroundColor Red
    throw
} finally {
    if ($transcriptStarted) {
        try {
            Stop-Transcript | Out-Null
        } catch {
            # ignore
        }
    }
}
