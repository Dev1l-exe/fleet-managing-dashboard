# Target Setup Guide — Windows 11 Pro over SSH

How to make each Windows 11 Pro laptop reachable by the Fleet Dashboard using the
built-in OpenSSH Server and a local administrator account.

> **Fast path from the dashboard:** open the dashboard on the laptop and expand
> **Connect this PC** on the login screen. It shows the address the dashboard sees, and the
> **Download setup script** button serves `bootstrap-target.bat`. Run it (it requests
> Administrator rights itself), then sign in → **Inventory → Connect this PC → Add this PC**
> (address pre-filled). The `.bat` is self-contained: it embeds the PowerShell logic and
> unpacks it to a temp file, so you only need the one download.

## 1. Prerequisites

- Windows 11 Pro (OpenSSH is a Windows optional feature — no third-party install).
- A **local** account (recommended) that is a member of the local **Administrators** group.
  - Domain / Entra accounts work, but local accounts avoid token/UPN quirks and are the
    model this dashboard was built and tested against.
- The laptop is on the same LAN as the dashboard host.

## 2. Enable and start OpenSSH Server

Easiest is the bundled script, run once on each laptop. The `.bat` elevates itself; the
`.ps1` needs an already-elevated PowerShell window. Both take the same options:

```bat
rem Command Prompt or double-click; add options as needed
bootstrap-target.bat -AuthorizedKey "ssh-ed25519 AAAA...your-dashboard-pubkey... fleet-dashboard"
```

```powershell
# PowerShell alternative (already elevated)
.\bootstrap-target.ps1 -AuthorizedKey "ssh-ed25519 AAAA...your-dashboard-pubkey... fleet-dashboard"
```

The script is safe to rerun and writes a timestamped transcript to
`C:\ProgramData\FleetDashboard\bootstrap-<timestamp>.log`. It also installs the
**Fleet SSHD Watchdog** (see section 3) automatically. Options:

| Option | Purpose |
| --- | --- |
| `-AuthorizedKey "<pubkey>"` | Install an OpenSSH public key (admin file by default). |
| `-UserAccount` | Put the key in the current user's `authorized_keys` instead of the admin file. |
| `-CreateFleetAccount` | Create a dedicated local admin for SSH. |
| `-FleetAccountName <name>` | Account name for `-CreateFleetAccount` (default `fleetadmin`). |
| `-FleetAccountPassword <SecureString>` | Non-interactive password; otherwise the script prompts. |
| `-SetNetworkPrivate` | Flip active Public network profiles to Private (needed for inbound SSH on new Wi-Fi). |
| `-OfflineSource <path>` | Install the OpenSSH capability from a Windows Feature-on-Demand source instead of Windows Update. |
| `-SkipCapabilityInstall` | Assume OpenSSH Server is already present and skip installation. |
| `-StaticIP <ipv4>` | Static address; defaults to the adapter's current address. |
| `-PrefixLength <1-32>` | Subnet prefix; defaults to the current prefix (else `24`). |
| `-Gateway <ipv4>` | Default gateway; defaults to the current gateway. |
| `-DnsServers <csv>` | Comma-separated DNS servers; defaults to the current servers. |
| `-InterfaceAlias <name>` | Adapter to configure (e.g. `"Wi-Fi"`); defaults to the default-route adapter. |
| `-KeepDhcp` | Leave networking untouched (skip the static-IP step). |
| `-UseDhcp` | Revert the adapter to DHCP and clear static DNS. |
| `-Yes` | Skip the confirmation prompt (useful for scripted runs). |

**Static IP is the default:** the script converts the current IPv4/prefix/gateway/DNS to a
static configuration, and warns (but continues) if the address answers ping. Use
`-KeepDhcp` when you only want to enable SSH, or pass explicit values to change the address.

Example with a dedicated account:

```bat
bootstrap-target.bat -CreateFleetAccount -FleetAccountName fleetadmin -SetNetworkPrivate
rem prompts for the account password, which is never written to the log
```

`docs/bootstrap-target.bat` is generated from `docs/bootstrap-target.ps1`, and the bootstrap
embeds `docs/sshd-watchdog.ps1`. The test suite fails if anything drifts, so after editing
either source run:

```powershell
python docs/sync-bootstrap.py
```

That refreshes both embedded copies (the watchdog inside the `.ps1`, and the whole `.ps1`
after the `#:PS1_BEGIN` marker in the `.bat`).

Or do it manually:

```powershell
# Install the OpenSSH Server capability
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0

# Start now and on every boot
Set-Service -Name sshd -StartupType Automatic
Start-Service sshd

# Optional: start the ssh-agent service too (needed if you use agent forwarding)
Set-Service -Name ssh-agent -StartupType Automatic
Start-Service ssh-agent
```

Verify locally:

```powershell
Get-Service sshd
```

## 2a. SSH watchdog (recommended)

Windows OpenSSH can sit in a state where it accepts TCP connections but never sends an SSH
banner. Every SSH-based feature then hangs or times out, while a naive port check reports the
station healthy. The watchdog probes for the banner from the station itself and restarts
`sshd` when it is genuinely wedged.

The bootstrap installs it automatically. To add it to an existing station, copy
`docs/sshd-watchdog.ps1` to the station and run it once in an elevated PowerShell:

```powershell
.\sshd-watchdog.ps1
# tune: -IntervalMinutes 5 -RequiredFailures 2 -MaxRestarts 3 -WindowMinutes 30
.\sshd-watchdog.ps1 -Uninstall
```

What it does:

- every 5 minutes connects to `127.0.0.1:22` and requires an `SSH-` banner within 3 seconds;
- restarts the `sshd` service after 2 consecutive failures (~10 minutes);
- performs at most 3 restarts per 30 minutes, then logs and backs off instead of thrashing;
- **never reboots the machine**;
- logs to `C:\ProgramData\FleetDashboard\sshd-watchdog.log` and keeps state in
  `sshd-watchdog.state`.

The installer only registers the task `Fleet SSHD Watchdog` (SYSTEM, hidden, at startup and
every 5 minutes). It deliberately does not probe inline, because restarting `sshd` would drop
the SSH session the installer usually runs in. The first check runs when the task fires.

## 3. Firewall

Windows normally creates the inbound rule when the capability installs. If not:

```powershell
New-NetFirewallRule -Name "OpenSSH-Server-In-TCP" `
  -DisplayName "OpenSSH Server (sshd)" `
  -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 -Profile Any
```

> On a fresh connection Windows often marks the network **Public**, which blocks
> inbound SSH even with this rule. Run the script with `-SetNetworkPrivate`, or set the
> profile to Private in **Settings → Network & internet**. Restrict port 22 to your
> local subnet where possible and never expose it to the internet.

## 3a. Static IP vs DHCP reservation

The setup script pins the **current** address as static by default. That keeps dashboard
records and `known_hosts` stable, but a static lease taken from the DHCP pool can later be
handed to another device. Prefer a **DHCP reservation** on the router where possible, or
choose an address outside the pool.

```bat
rem Pin the current address (default; asks for confirmation)
bootstrap-target.bat

rem Choose a specific address, gateway, and DNS
bootstrap-target.bat -StaticIP 192.0.2.150 -PrefixLength 24 -Gateway 192.0.2.1 -DnsServers 192.0.2.1,1.1.1.1

rem Leave networking alone, or revert to DHCP
bootstrap-target.bat -KeepDhcp
bootstrap-target.bat -UseDhcp -Yes
```

Notes:

- Static configuration is **per adapter, not per Wi-Fi SSID** — laptops that also join other
  networks may lose connectivity there. Use DHCP reservations if that applies.
- Run the script locally, not over SSH/RDP: changing the address drops remote sessions.
- `-UseDhcp` waits up to 15 seconds for a lease; if none arrives, run `ipconfig /renew`.
- If the chosen address answers ping, the script warns and continues; the summary repeats
  the conflict warning.

## 4. Default shell

The dashboard always invokes an explicit interpreter, so this is optional. To make
interactive `ssh` sessions land in PowerShell instead of `cmd`:

```powershell
New-Item -Path "HKLM:\SOFTWARE\OpenSSH" -Force | Out-Null
Set-ItemProperty -Path "HKLM:\SOFTWARE\OpenSSH" -Name DefaultShell `
  -Value "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
```

Set it to `...\cmd.exe` for CMD.

## 5. Authentication

### Password auth (already supported)

`C:\ProgramData\ssh\sshd_config` normally ships with:

```
PasswordAuthentication yes
PubkeyAuthentication yes
```

If you changed it, set `PasswordAuthentication yes` and restart:

```powershell
Restart-Service sshd
```

Test from the dashboard host:

```powershell
ssh Administrator@192.0.2.50 whoami
```

### SSH key auth (recommended)

Keys avoid storing a password per host and make unattended runs reliable.

On the **dashboard** host:

```powershell
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\fleet_dashboard" -C "fleet-dashboard"
Get-Content "$env:USERPROFILE\.ssh\fleet_dashboard.pub"
```

On each **target**, install the public key. **Important:** for members of the local
Administrators group, Windows OpenSSH ignores `%USERPROFILE%\.ssh\authorized_keys`
and reads `C:\ProgramData\ssh\administrators_authorized_keys` instead.

```powershell
# elevated PowerShell on the target
$key = "ssh-ed25519 AAAA...the-public-key... fleet-dashboard"
$file = "C:\ProgramData\ssh\administrators_authorized_keys"
Add-Content -Path $file -Value $key -Encoding ASCII
# ACLs must be locked down or the key is rejected.
# SIDs work on non-English Windows too (BUILTIN\Administrators and NT AUTHORITY\SYSTEM).
icacls $file /inheritance:r /grant "*S-1-5-32-544:F" /grant "*S-1-5-18:F"
```

For a **standard** (non-admin) account, use the user file instead:

```powershell
$dir = "$env:USERPROFILE\.ssh"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
Add-Content -Path "$dir\authorized_keys" -Value $key
icacls "$dir\authorized_keys" /inheritance:r /grant "$($env:USERNAME):F"
```

Then enter the **private key path** (`C:\Users\<you>\.ssh\fleet_dashboard`) in the host's
edit dialog and pick "SSH key" as the auth method.

## 6. Admin-session quirks you should know

- **Elevation:** a local administrator who logs in over SSH gets an **elevated** session.
  System-wide cleanup (`C:\Windows\Temp`, other users' profiles) therefore works without
  UAC prompts — but it also means the dashboard's stored credentials are powerful.
  Protect the dashboard host and prefer keys.
- **`administrators_authorized_keys`:** wrong file or loose ACLs are the most common
  reason key auth silently fails for admin accounts.
- **Encoding:** PowerShell may emit BOM/CLIXML noise. The dashboard writes scripts as
  UTF-8 with BOM and sets `[Console]::OutputEncoding = UTF8` so output renders cleanly.
- **SFTP transport:** scripts are uploaded to `C:\Windows\Temp\fleet-*.ps1|.bat` and run
  with an explicit interpreter, then deleted. This avoids command-line quoting bugs.
  A non-admin account may not be able to write to `C:\Windows\Temp`.
- **GUI apps and popups:** SSH sessions run in **session 0**, so `Wscript.Shell.Popup`,
  `notepad`, etc. are invisible and block the command until it times out. Use the
  dashboard's **Popup** quick command (it pastes `msg * /time:60 "..."`; review, then
  press **Run on selected**) to show a message on the logged-in desktop; it returns
  immediately.

## 7. Verify from the dashboard host

```powershell
# raw reachability
Test-NetConnection 192.0.2.50 -Port 22

# key auth without a password prompt
ssh -o BatchMode=yes -i "$env:USERPROFILE\.ssh\fleet_dashboard" Administrator@192.0.2.50 whoami
```

Then in the dashboard use **Add PC → Test SSH connection**.

## 8. Collect facts for the inventory

`bootstrap-target.bat` (or `.ps1`) prints a summary with hostname, IPv4 address, username, port,
MAC address, sshd status, firewall state, IP mode and the log path. If the adapter was pinned
static (the default), record that address in the dashboard. If you used `-KeepDhcp`, use the
MAC address to create a **DHCP reservation** on your router (`192.0.2.1` in this example) so
laptop IPs stop drifting, then record the reserved IP.

If something fails, open the latest `C:\ProgramData\FleetDashboard\bootstrap-*.log`; the
script prints the same path on screen and in its final summary.
