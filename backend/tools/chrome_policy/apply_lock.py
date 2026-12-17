#!/usr/bin/env python
"""Apply the Fleet Chrome lock baseline to station Chrome policies.

This ports the registry settings from the original site Chrome lock script
(extensions, profile lock, guest mode, developer mode, safe browsing) to the
fleet without touching the Fleet proxy policy values (ProxyMode, ProxyPacUrl,
and friends).

The tool:

1. Backs up the current Chrome policy values to
   ``C:\\ProgramData\\Fleet\\chrome-policy-backups`` on the station.
2. Writes the lock values under ``HKLM\\SOFTWARE\\Policies\\Google\\Chrome``.
3. Reconciles the allow, force-install, and block lists so stale entries do not
   linger.
4. Restarts Chrome through an interactive scheduled task when it was running
   before the change, preserving the original profile and shortcut arguments
   recorded by the new-tab rollout when available.
5. Reads the policy back and reports the result.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import asyncssh

BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))

from app.config import AppConfig  # noqa: E402
from app.secrets_store import SecretsStore  # noqa: E402
from app.store.inventory import InventoryStore  # noqa: E402

DATA_DIR = BACKEND_DIR / "data"

# Retired extensions that must not be allowlisted or force-installed. The
# ExtensionInstallBlocklist policy is set to '*', so these are disabled (and
# uninstalled once removed from the force-install list) on every station.
BLOCK_SITE_EXTENSIONS = [
    "nkedbnokglppcmiencngilkkhhnpcfjb",  # Block Site 0.2.5
    "lebiggkccaodkkmjeimmbogdedcpnmfb",  # Block Site 0.6.3
]
ALLOWED_EXTENSIONS = [
    "aapbdbdomjkkjkaonfhkkikfgjllcleb",  # Google Translate
    "fbeffbjdlemaoicjdapfpikkikjoneco",  # existing approved extension
    "ddkjiahejlhfcafbddmgiahcphecmpfh",  # uBlock Origin Lite
    "koccgpapcmnpikpnelhoiopakandghpc",  # A New Homepage
]
FORCE_INSTALL_EXTENSIONS = list(ALLOWED_EXTENSIONS)
UPDATE_URL = "https://clients2.google.com/service/update2/crx"
BLOCK_ALL = ["*"]

POLICY_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
$result = [ordered]@{
  hostname = $env:COMPUTERNAME
  user = $env:USERNAME
  ok = $false
  errors = @()
  policy_path = 'HKLM:\SOFTWARE\Policies\Google\Chrome'
  backup = ''
  was_running = $false
  chrome_before = 0
  chrome_sessions_before = @()
  restarted = $false
  restart_mode = ''
  chrome_after = 0
  chrome_sessions_after = @()
  profile_name = ''
  chrome_args = ''
  readback = [ordered]@{ top = [ordered]@{}; allowlist = [ordered]@{}; forcelist = [ordered]@{}; blocklist = [ordered]@{} }
}

function Read-PolicyMap([string]$Path) {
  $map = [ordered]@{}
  if (Test-Path -LiteralPath $Path) {
    $item = Get-ItemProperty -LiteralPath $Path -ErrorAction SilentlyContinue
    if ($item) {
      foreach ($p in $item.PSObject.Properties) {
        if ($p.Name -notlike 'PS*') { $map[$p.Name] = $p.Value }
      }
    }
  }
  return ,$map
}

function Set-Dword([string]$Path, [string]$Name, [int]$Value) {
  New-ItemProperty -Path $Path -Name $Name -Value $Value -PropertyType DWord -Force | Out-Null
}

function Set-PolicyList([string]$Path, [string[]]$Values) {
  New-Item -Path $Path -Force | Out-Null
  $item = Get-ItemProperty -LiteralPath $Path -ErrorAction SilentlyContinue
  if ($item) {
    foreach ($p in $item.PSObject.Properties) {
      if ($p.Name -notlike 'PS*') {
        Remove-ItemProperty -LiteralPath $Path -Name $p.Name -ErrorAction SilentlyContinue
      }
    }
  }
  $index = 1
  foreach ($value in $Values) {
    New-ItemProperty -Path $Path -Name ([string]$index) -Value $value -PropertyType String -Force | Out-Null
    $index++
  }
}

try {
  $policyPath = [string]$result.policy_path
  $backupRoot = 'C:\ProgramData\Fleet\chrome-policy-backups'
  $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
  $backupPath = Join-Path $backupRoot ("$env:COMPUTERNAME-$stamp.json")
  New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null

  # Capture the current policy before changing it. The top-level values include
  # the Fleet proxy policy, so they are backed up and preserved.
  $backup = [ordered]@{
    hostname = $env:COMPUTERNAME
    timestamp = (Get-Date).ToString('o')
    top = Read-PolicyMap $policyPath
    allowlist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallAllowlist')
    forcelist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallForcelist')
    blocklist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallBlocklist')
  }
  $backup | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $backupPath -Encoding UTF8
  $result.backup = $backupPath

  $before = @(Get-Process chrome -ErrorAction SilentlyContinue)
  $result.chrome_before = $before.Count
  $result.chrome_sessions_before = @($before | ForEach-Object { $_.SessionId } | Select-Object -Unique)
  $result.was_running = ($before.Count -gt 0)

  # Fleet Chrome lock baseline values. Never recreate the key: on an
  # existing key New-Item -Force deletes every value, including the Fleet proxy
  # policy (ProxyMode, ProxyPacUrl, ProxyPacMandatory, DnsOverHttpsMode,
  # QuicAllowed).
  if (-not (Test-Path -LiteralPath $policyPath)) {
    New-Item -Path $policyPath -Force | Out-Null
  }
  Set-Dword $policyPath 'BrowserAddPersonEnabled' 0
  Set-Dword $policyPath 'BrowserGuestModeEnabled' 0
  Set-Dword $policyPath 'ExtensionDeveloperModeSettings' 1
  Set-Dword $policyPath 'SafeBrowsingProtectionLevel' 1

  Set-PolicyList (Join-Path $policyPath 'ExtensionInstallBlocklist') @('*')
  Set-PolicyList (Join-Path $policyPath 'ExtensionInstallAllowlist') @('__ALLOWED__')
  Set-PolicyList (Join-Path $policyPath 'ExtensionInstallForcelist') @('__FORCED__')

  # Read the effective policy back.
  $result.readback.top = Read-PolicyMap $policyPath
  $result.readback.allowlist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallAllowlist')
  $result.readback.forcelist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallForcelist')
  $result.readback.blocklist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallBlocklist')

  # Determine the profile and original Chrome arguments for the restart.
  $exe = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
  $prepPath = 'C:\ProgramData\Fleet\newtab-work\prep.json'
  if (Test-Path -LiteralPath $prepPath) {
    try {
      $prep = Get-Content -LiteralPath $prepPath -Raw | ConvertFrom-Json
      if ($prep.chrome_exe) { $exe = [string]$prep.chrome_exe }
      if ($prep.profile_name) { $result.profile_name = [string]$prep.profile_name }
      if ($prep.chrome_args) { $result.chrome_args = [string]$prep.chrome_args }
    } catch {}
  }
  if (-not $result.profile_name) {
    $ud = Join-Path $env:LOCALAPPDATA 'Google\Chrome\User Data'
    $statePath = Join-Path $ud 'Local State'
    if (Test-Path -LiteralPath $statePath) {
      try {
        $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        if ($state.profile.last_used) { $result.profile_name = [string]$state.profile.last_used }
      } catch {}
    }
  }
  if (-not $result.profile_name) { $result.profile_name = 'Default' }
  if ([string]::IsNullOrWhiteSpace($result.chrome_args)) {
    $result.chrome_args = '--profile-directory="' + $result.profile_name + '"'
  }

  if ($result.was_running) {
    Get-Process chrome -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    for ($i = 0; $i -lt 10; $i++) {
      if (-not (Get-Process chrome -ErrorAction SilentlyContinue)) { break }
      Start-Sleep -Seconds 1
    }

    $taskName = 'FleetChromePolicyLaunch'
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    $action = New-ScheduledTaskAction -Execute $exe -Argument $result.chrome_args -WorkingDirectory (Split-Path -LiteralPath $exe)
    $principal = New-ScheduledTaskPrincipal -UserId ("$env:COMPUTERNAME\$env:USERNAME") -LogonType Interactive -RunLevel Limited
    $mode = 'interactive-task'
    try {
      Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Force | Out-Null
      Start-ScheduledTask -TaskName $taskName
    } catch {
      $mode = 'start-process'
      Start-Process -FilePath $exe -ArgumentList $result.chrome_args
    }
    $result.restart_mode = $mode

    $after = @()
    for ($i = 0; $i -lt 20; $i++) {
      Start-Sleep -Seconds 1
      $after = @(Get-Process chrome -ErrorAction SilentlyContinue | Where-Object { $_.SessionId -ne 0 })
      if ($after.Count -gt 0) { break }
    }
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    $result.chrome_after = $after.Count
    $result.chrome_sessions_after = @($after | ForEach-Object { $_.SessionId } | Select-Object -Unique)
    $result.restarted = ($after.Count -gt 0)
    if (-not $result.restarted) { $result.errors += 'Chrome did not come back in a desktop session' }
  } else {
    $result.restart_mode = 'not-needed'
  }

  # Verify the four scalar values and the three lists.
  $expectedTop = [ordered]@{
    BrowserAddPersonEnabled = 0
    BrowserGuestModeEnabled = 0
    ExtensionDeveloperModeSettings = 1
    SafeBrowsingProtectionLevel = 1
  }
  foreach ($name in $expectedTop.Keys) {
    if ([int]$result.readback.top[$name] -ne [int]$expectedTop[$name]) {
      $result.errors += "Policy $name is $($result.readback.top[$name]), expected $($expectedTop[$name])"
    }
  }
  $allowValues = @($result.readback.allowlist.Values | Sort-Object)
  $expectedAllow = @(@('__ALLOWED__') | Sort-Object)
  if (($allowValues -join ',') -ne ($expectedAllow -join ',')) {
    $result.errors += "Allowlist mismatch: $($allowValues -join ',')"
  }
  $forceValues = @($result.readback.forcelist.Values | Sort-Object)
  $expectedForce = @(@('__FORCED__') | Sort-Object)
  if (($forceValues -join ',') -ne ($expectedForce -join ',')) {
    $result.errors += "Forcelist mismatch: $($forceValues -join ',')"
  }
  $blockValues = @($result.readback.blocklist.Values)
  if (-not ($blockValues -contains '*')) {
    $result.errors += "Blocklist does not contain '*'"
  }

  # Values that were already present (notably the Fleet proxy policy) must
  # survive the lock apply unchanged.
  foreach ($name in $backup.top.Keys) {
    if ($expectedTop.Contains($name)) { continue }
    if (-not $result.readback.top.Contains($name)) {
      $result.errors += "Existing policy $name was removed"
    } elseif ([string]$result.readback.top[$name] -ne [string]$backup.top[$name]) {
      $result.errors += "Existing policy $name changed from $($backup.top[$name]) to $($result.readback.top[$name])"
    }
  }

  $result.ok = ($result.errors.Count -eq 0)
  $result | ConvertTo-Json -Depth 10 -Compress
  exit 0
} catch {
  $result.errors += $_.Exception.Message
  $result | ConvertTo-Json -Depth 10 -Compress
  exit 1
}
"""


def station_number(record: dict[str, Any]) -> int:
    match = re.search(r"(\d+)\s*$", str(record.get("display_name", "")))
    return int(match.group(1)) if match else 9999


def normalize(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(value).lower())


def selected(record: dict[str, Any], terms: list[str] | None) -> bool:
    if not terms:
        return True
    name = str(record.get("display_name", ""))
    number = str(station_number(record))
    for term in terms:
        raw = str(term).strip()
        if not raw:
            continue
        if raw.isdigit() and raw == number:
            return True
        if normalize(raw) in {normalize(name), f"station{number}"}:
            return True
    return False


def connection_kwargs(record: dict[str, Any], config: AppConfig, secrets: SecretsStore) -> dict[str, Any]:
    auth = record.get("auth") or {}
    kwargs: dict[str, Any] = {
        "host": record["host"],
        "port": int(record.get("port", 22)),
        "username": record["username"],
        "connect_timeout": 30,
        "login_timeout": 60,
        "known_hosts": str(config.known_hosts_path),
    }
    if auth.get("type") == "key":
        kwargs["client_keys"] = [auth["key_path"]]
        if auth.get("passphrase"):
            kwargs["passphrase"] = auth["passphrase"]
    else:
        password = secrets.get(auth.get("secret_ref"))
        if not password:
            raise RuntimeError(f"no stored password for {record.get('display_name')}")
        kwargs["password"] = password
    return kwargs


def parse_json_output(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        text = line.strip().lstrip("\ufeff")
        if text.startswith("{") and text.endswith("}"):
            return json.loads(text)
    raise RuntimeError(f"expected JSON output, got: {stdout!r}")


def build_script(dry_run: bool) -> str:
    allowed = ",".join(f"'{item}'" for item in ALLOWED_EXTENSIONS)
    forced = ",".join(f"'{item};{UPDATE_URL}'" for item in FORCE_INSTALL_EXTENSIONS)
    script = POLICY_PS.replace("'__ALLOWED__'", allowed).replace("'__FORCED__'", forced)
    if dry_run:
        # Stop before the writes and the restart, but still return the backup
        # path and current Chrome state.
        marker = "  # Fleet Chrome lock baseline values."
        script = script.replace(
            marker,
            "  $result.ok = $true\n  $result | ConvertTo-Json -Depth 10 -Compress\n  exit 0\n\n" + marker,
        )
    return script


async def apply_host(
    record: dict[str, Any],
    config: AppConfig,
    secrets: SecretsStore,
    semaphore: asyncio.Semaphore,
    dry_run: bool,
) -> dict[str, Any]:
    name = str(record.get("display_name", record.get("id")))
    async with semaphore:
        started = time.time()
        try:
            conn = None
            last_error = None
            for attempt in range(1, 4):
                try:
                    conn = await asyncssh.connect(
                        **connection_kwargs(record, config, secrets)
                    )
                    break
                except Exception as error:  # noqa: BLE001 - retry transient SSH failures
                    last_error = error
                    if attempt < 3:
                        print(
                            f"{name}: connect attempt {attempt} failed "
                            f"({type(error).__name__}: {error}); retrying"
                        )
                        await asyncio.sleep(2)
            if conn is None:
                raise last_error or RuntimeError("SSH connection failed")

            async with conn:
                encoded = base64.b64encode(
                    build_script(dry_run).encode("utf-16-le")
                ).decode("ascii")
                result = await conn.run(
                    "powershell -NoProfile -ExecutionPolicy Bypass "
                    f"-EncodedCommand {encoded}",
                    timeout=240,
                    check=False,
                )
                payload = parse_json_output(result.stdout or "")
                if payload.get("backup"):
                    local_copy = DATA_DIR / "chrome-policy-backups" / Path(
                        str(payload["backup"])
                    ).name
                    local_copy.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        sftp = await conn.start_sftp_client()
                        try:
                            await asyncio.wait_for(
                                sftp.get(
                                    str(payload["backup"]).replace("\\", "/"),
                                    str(local_copy),
                                ),
                                60,
                            )
                        finally:
                            sftp.exit()
                    except Exception as error:  # noqa: BLE001 - backup copy is best effort
                        payload.setdefault("warnings", []).append(
                            f"could not download backup: {error}"
                        )

            payload.update(
                {
                    "station": name,
                    "host": record.get("host"),
                    "seconds": round(time.time() - started, 1),
                    "dry_run": dry_run,
                }
            )
            state = "dry-run" if dry_run else ("ok" if payload.get("ok") else "FAILED")
            print(
                f"{name}: {state} (profile={payload.get('profile_name')}, "
                f"chrome_before={payload.get('chrome_before')}, "
                f"restarted={payload.get('restarted')}, "
                f"mode={payload.get('restart_mode')}, "
                f"{payload.get('seconds')}s)"
            )
            for error in payload.get("errors") or []:
                print(f"  ! {error}")
            for warning in payload.get("warnings") or []:
                print(f"  ~ {warning}")
            return payload
        except Exception as error:  # noqa: BLE001
            print(f"{name}: FAILED - {error}")
            return {
                "station": name,
                "host": record.get("host"),
                "ok": False,
                "error": str(error),
                "seconds": round(time.time() - started, 1),
            }


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", default=None)
    parser.add_argument("--exclude", nargs="*", default=["16"])
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    config = AppConfig()
    secrets = SecretsStore(config.secrets_path, config.master_key)
    inventory = InventoryStore(config.inventory_path, config.default_settings())

    records = [rec for rec in inventory.hosts() if rec.get("enabled", True)]
    if args.only:
        records = [rec for rec in records if selected(rec, args.only)]
    if args.exclude:
        records = [rec for rec in records if not selected(rec, args.exclude)]
    records.sort(key=station_number)
    if not records:
        print("No stations matched.")
        return 1

    print(
        f"Applying Chrome lock to {len(records)} station(s) "
        f"with concurrency={args.concurrency}"
        + (" (dry run)" if args.dry_run else "")
    )
    print(
        f"Allowed extensions: {len(ALLOWED_EXTENSIONS)}; "
        f"force-installed: {len(FORCE_INSTALL_EXTENSIONS)}"
    )
    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    results = await asyncio.gather(
        *(
            apply_host(rec, config, secrets, semaphore, args.dry_run)
            for rec in records
        )
    )

    failures = [item for item in results if not item.get("ok")]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = DATA_DIR / f"chrome-lock-{time.strftime('%Y%m%d-%H%M%S')}.json"
    log_path.write_text(json.dumps({"results": results}, indent=2), "utf-8")

    print("\nSummary")
    print(f"  succeeded: {len(results) - len(failures)}")
    print(f"  failed:    {len(failures)}")
    print(f"  log:       {log_path}")
    for item in failures:
        print(f"  - {item['station']}: {item.get('error') or item.get('errors')}")
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
