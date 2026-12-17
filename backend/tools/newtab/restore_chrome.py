#!/usr/bin/env python
"""Restart Chrome on stations where the new-tab apply left it closed.

The first fleet pass hit a Task Scheduler limitation with an empty argument
string, so Chrome stayed closed on some stations. This tool reads the prep
metadata saved during the apply, restores the active profile, and launches
Chrome through an interactive scheduled task in the logged-in desktop session.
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

RESTART_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
try {
  $existing = @(Get-Process chrome -ErrorAction SilentlyContinue |
    Where-Object { $_.SessionId -ne 0 })
  if ($existing.Count -gt 0) {
    [pscustomobject]@{
      ok = $true
      state = 'already-running'
      count = $existing.Count
      sessions = @($existing | ForEach-Object { $_.SessionId } | Select-Object -Unique)
    } | ConvertTo-Json -Compress
    exit 0
  }

  $exe = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
  $profileName = ''
  $chromeArgs = ''
  $prepPath = 'C:\ProgramData\Fleet\newtab-work\prep.json'
  if (Test-Path -LiteralPath $prepPath) {
    $prep = Get-Content -LiteralPath $prepPath -Raw | ConvertFrom-Json
    if ($prep.chrome_exe) { $exe = [string]$prep.chrome_exe }
    if ($prep.profile_name) { $profileName = [string]$prep.profile_name }
    if ($prep.chrome_args) { $chromeArgs = [string]$prep.chrome_args }
  }

  if (-not $profileName) {
    $ud = Join-Path $env:LOCALAPPDATA 'Google\Chrome\User Data'
    $statePath = Join-Path $ud 'Local State'
    if (Test-Path -LiteralPath $statePath) {
      try {
        $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        if ($state.profile.last_used) { $profileName = [string]$state.profile.last_used }
      } catch {}
    }
  }
  if (-not $profileName) { $profileName = 'Default' }
  if ([string]::IsNullOrWhiteSpace($chromeArgs)) {
    $chromeArgs = '--profile-directory="' + $profileName + '"'
  }

  $taskName = 'FleetRestoreChrome'
  $action = New-ScheduledTaskAction -Execute $exe -Argument $chromeArgs -WorkingDirectory (Split-Path -LiteralPath $exe)
  $principal = New-ScheduledTaskPrincipal -UserId ("$env:COMPUTERNAME\$env:USERNAME") -LogonType Interactive -RunLevel Limited
  $mode = 'interactive-task'
  try {
    Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Force | Out-Null
    Start-ScheduledTask -TaskName $taskName
  } catch {
    $mode = 'start-process'
    Start-Process -FilePath $exe -ArgumentList $chromeArgs
  }

  $count = 0
  for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 1
    $count = @(Get-Process chrome -ErrorAction SilentlyContinue |
      Where-Object { $_.SessionId -ne 0 }).Count
    if ($count -gt 0) { break }
  }
  Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue

  $procs = @(Get-Process chrome -ErrorAction SilentlyContinue |
    Where-Object { $_.SessionId -ne 0 })
  [pscustomobject]@{
    ok = ($procs.Count -gt 0)
    state = $(if ($procs.Count -gt 0) { 'started' } else { 'failed' })
    count = $procs.Count
    sessions = @($procs | ForEach-Object { $_.SessionId } | Select-Object -Unique)
    mode = $mode
    profile = $profileName
    args = $chromeArgs
  } | ConvertTo-Json -Compress
  exit 0
} catch {
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
"""


def station_number(record: dict[str, Any]) -> int:
    match = re.search(r"(\d+)\s*$", str(record.get("display_name", "")))
    return int(match.group(1)) if match else 9999


def normalize(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(value).lower())


def selected(record: dict[str, Any], terms: list[str]) -> bool:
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


def parse_json_output(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        text = line.strip().lstrip("\ufeff")
        if text.startswith("{") and text.endswith("}"):
            return json.loads(text)
    raise RuntimeError(f"expected JSON output, got: {stdout!r}")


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


async def restart_host(
    record: dict[str, Any],
    config: AppConfig,
    secrets: SecretsStore,
    semaphore: asyncio.Semaphore,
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
                except Exception as error:  # noqa: BLE001
                    last_error = error
                    if attempt < 3:
                        await asyncio.sleep(2)
            if conn is None:
                raise last_error or RuntimeError("SSH connection failed")

            async with conn:
                encoded = base64.b64encode(RESTART_PS.encode("utf-16-le")).decode("ascii")
                result = await conn.run(
                    "powershell -NoProfile -ExecutionPolicy Bypass "
                    f"-EncodedCommand {encoded}",
                    timeout=180,
                    check=False,
                )
                if result.exit_status != 0:
                    detail = (result.stderr or result.stdout or "").strip()
                    raise RuntimeError(detail or f"exit status {result.exit_status}")
                payload = parse_json_output(result.stdout or "")
            payload.update(
                {
                    "station": name,
                    "host": record.get("host"),
                    "seconds": round(time.time() - started, 1),
                }
            )
            print(
                f"{name}: {payload.get('state')} "
                f"(profile={payload.get('profile')}, count={payload.get('count')}, "
                f"mode={payload.get('mode')})"
            )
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
    parser.add_argument("--concurrency", type=int, default=3)
    args = parser.parse_args()

    config = AppConfig()
    secrets = SecretsStore(config.secrets_path, config.master_key)
    inventory = InventoryStore(config.inventory_path, config.default_settings())
    records = [rec for rec in inventory.hosts() if rec.get("enabled", True)]
    if args.only:
        records = [rec for rec in records if selected(rec, args.only)]
    records.sort(key=station_number)
    if not records:
        print("No stations matched.")
        return 1

    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    results = await asyncio.gather(
        *(restart_host(rec, config, secrets, semaphore) for rec in records)
    )
    failures = [item for item in results if not item.get("ok")]
    print(f"\nRestored: {len(results) - len(failures)}  Failed: {len(failures)}")
    if failures:
        for item in failures:
            print(f"  - {item['station']}: {item.get('error')}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
