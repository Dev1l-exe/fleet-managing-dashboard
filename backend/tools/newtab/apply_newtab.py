#!/usr/bin/env python
"""Apply A New Homepage settings to station Chrome profiles over SSH.

The extension keeps its bookmarks and theme in the profile's Local Storage
LevelDB. Chrome policy cannot seed that data, so this tool:

1. stops Chrome on the station,
2. backs up the existing Local Storage database,
3. downloads a copy and merges the captured extension values with classic-level,
4. swaps the merged database back in,
5. restarts Chrome with the same command line it had before.

Station 16 is excluded by default, per the current rollout instruction.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import asyncssh

BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))

from app.config import AppConfig  # noqa: E402
from app.secrets_store import SecretsStore  # noqa: E402
from app.store.inventory import InventoryStore  # noqa: E402

TOOL_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = BACKEND_DIR / "data" / "newtab-settings.json"
WORK_ROOT = Path(tempfile.gettempdir()) / "fleet-newtab-work"
REMOTE_WORK = "C:/ProgramData/Fleet/newtab-work"
REQUIRED_KEYS = [
    "Bookmarks",
    "ColorSheme",
    "Setting",
    "dragFuntion",
    "groupFolding",
    "hideLinkIcons",
    "hideMenuIcons",
    "hideTips",
    "openLink",
]
EXCLUDED_STATIONS = {16}

PREP_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
try {
  $ud = Join-Path $env:LOCALAPPDATA 'Google\Chrome\User Data'
  $profileName = 'Default'
  $statePath = Join-Path $ud 'Local State'
  if (Test-Path -LiteralPath $statePath) {
    try {
      $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
      if ($state.profile.last_used) { $profileName = [string]$state.profile.last_used }
    } catch {}
  }
  $profileDir = Join-Path $ud $profileName
  $ls = Join-Path $profileDir 'Local Storage\leveldb'
  if (-not (Test-Path -LiteralPath $ls) -and $profileName -ne 'Default') {
    $profileName = 'Default'
    $profileDir = Join-Path $ud $profileName
    $ls = Join-Path $profileDir 'Local Storage\leveldb'
  }
  if (-not (Test-Path -LiteralPath $ls)) {
    $candidates = @(Get-ChildItem -LiteralPath $ud -Directory -ErrorAction SilentlyContinue |
      Where-Object { $_.Name -eq 'Default' -or $_.Name -like 'Profile *' } |
      ForEach-Object { Join-Path $_.FullName 'Local Storage\leveldb' } |
      Where-Object { Test-Path -LiteralPath $_ } |
      ForEach-Object { Get-Item -LiteralPath $_ })
    if ($candidates.Count -eq 0) { throw "Local Storage not found under $ud" }
    $ls = ($candidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
    $profileDir = Split-Path -LiteralPath (Split-Path -LiteralPath $ls -Parent) -Parent
    $profileName = Split-Path -LiteralPath $profileDir -Leaf
  }
  $work = Join-Path $env:ProgramData 'Fleet\newtab-work'
  New-Item -ItemType Directory -Force -Path $work | Out-Null
  $zip = Join-Path $work 'leveldb-before.zip'
  $metaPath = Join-Path $work 'prep.json'
  Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $metaPath -Force -ErrorAction SilentlyContinue

  $main = @(Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" |
    Where-Object { $_.CommandLine -notmatch '--type=' } | Select-Object -First 1)
  $wasRunning = $main.Count -gt 0
  $chromeExe = ''
  $chromeArgs = ''
  $chromeCount = @(Get-Process chrome -ErrorAction SilentlyContinue).Count
  if ($wasRunning) {
    $chromeExe = [string]$main[0].ExecutablePath
    $cmd = [string]$main[0].CommandLine
    if ($chromeExe -and $cmd.StartsWith('"' + $chromeExe + '"')) {
      $chromeArgs = $cmd.Substring($chromeExe.Length + 2).TrimStart()
    } elseif ($chromeExe) {
      $chromeArgs = $cmd.Substring($chromeExe.Length).TrimStart()
    }
  }

  foreach ($p in @(Get-Process chrome -ErrorAction SilentlyContinue)) {
    try { $null = $p.CloseMainWindow() } catch {}
  }
  Start-Sleep -Seconds 3
  for ($i = 0; $i -lt 6; $i++) {
    $procs = @(Get-Process chrome -ErrorAction SilentlyContinue)
    if ($procs.Count -eq 0) { break }
    $procs | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800
  }
  if (@(Get-Process chrome -ErrorAction SilentlyContinue).Count -gt 0) {
    throw 'Chrome is still running; cannot read the Local Storage database'
  }

  $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
  $backup = Join-Path (Join-Path $env:ProgramData 'Fleet\newtab-backups') ("$env:COMPUTERNAME-$stamp")
  New-Item -ItemType Directory -Force -Path $backup | Out-Null
  Copy-Item -Path (Join-Path $ls '*') -Destination $backup -Force -Recurse

  $stage = Join-Path $work 'in'
  if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
  New-Item -ItemType Directory -Force -Path $stage | Out-Null
  Get-ChildItem -LiteralPath $ls -File | Where-Object { $_.Name -ne 'LOCK' } | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $stage $_.Name) -Force
  }
  Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $zip -Force

  $extPath = Join-Path $profileDir 'Extensions\koccgpapcmnpikpnelhoiopakandghpc'
  $result = [pscustomobject]@{
    hostname = $env:COMPUTERNAME
    profile = $ud
    profile_name = $profileName
    profile_dir = $profileDir
    leveldb = $ls
    work = $work
    zip = $zip
    backup = $backup
    extension_installed = (Test-Path -LiteralPath $extPath)
    was_running = $wasRunning
    chrome_processes_before = $chromeCount
    chrome_exe = $chromeExe
    chrome_args = $chromeArgs
  }
  $json = $result | ConvertTo-Json -Compress
  Set-Content -LiteralPath $metaPath -Value $json -Encoding UTF8
  Write-Output $json
  exit 0
} catch {
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
"""

FINALIZE_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
$swapped = $false
$backup = $null
$ls = $null
try {
  $work = Join-Path $env:ProgramData 'Fleet\newtab-work'
  $metaPath = Join-Path $work 'prep.json'
  $zip = Join-Path $work 'leveldb-after.zip'
  if (-not (Test-Path -LiteralPath $metaPath)) { throw 'prep.json is missing' }
  if (-not (Test-Path -LiteralPath $zip)) { throw 'leveldb-after.zip is missing' }
  $prep = Get-Content -LiteralPath $metaPath -Raw | ConvertFrom-Json
  $ls = [string]$prep.leveldb
  $backup = [string]$prep.backup
  if (-not (Test-Path -LiteralPath $backup)) { throw "Backup not found: $backup" }

  foreach ($p in @(Get-Process chrome -ErrorAction SilentlyContinue)) {
    try { $null = $p.CloseMainWindow() } catch {}
  }
  Start-Sleep -Seconds 2
  for ($i = 0; $i -lt 5; $i++) {
    $procs = @(Get-Process chrome -ErrorAction SilentlyContinue)
    if ($procs.Count -eq 0) { break }
    $procs | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800
  }
  if (@(Get-Process chrome -ErrorAction SilentlyContinue).Count -gt 0) {
    throw 'Chrome is still running; cannot replace the Local Storage database'
  }

  $stage = Join-Path $work 'out'
  if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
  Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force
  if (-not (Test-Path -LiteralPath (Join-Path $stage 'CURRENT'))) {
    throw 'Merged database is missing CURRENT'
  }
  if (-not (Get-ChildItem -LiteralPath $stage -Filter 'MANIFEST-*' -File)) {
    throw 'Merged database is missing a MANIFEST'
  }

  $swapped = $true
  Remove-Item -LiteralPath $ls -Recurse -Force
  New-Item -ItemType Directory -Force -Path $ls | Out-Null
  Copy-Item -Path (Join-Path $stage '*') -Destination $ls -Force
  Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue

  $restarted = $false
  $restartMode = 'not-needed'
  if ([bool]$prep.was_running -and $prep.chrome_exe) {
    $exe = [string]$prep.chrome_exe
    $chromeArgs = [string]$prep.chrome_args
    if ([string]::IsNullOrWhiteSpace($chromeArgs)) {
      $profileName = [string]$prep.profile_name
      if (-not $profileName) { $profileName = 'Default' }
      $chromeArgs = '--profile-directory="' + $profileName + '"'
    }
    $taskName = 'FleetNewTabLaunch'
    try {
      $action = New-ScheduledTaskAction -Execute $exe -Argument $chromeArgs -WorkingDirectory (Split-Path -LiteralPath $exe)
      $principal = New-ScheduledTaskPrincipal -UserId ("$env:COMPUTERNAME\$env:USERNAME") -LogonType Interactive -RunLevel Limited
      Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Force | Out-Null
      Start-ScheduledTask -TaskName $taskName
      $count = 0
      for ($i = 0; $i -lt 15; $i++) {
        Start-Sleep -Seconds 1
        $count = @(Get-Process chrome -ErrorAction SilentlyContinue |
          Where-Object { $_.SessionId -ne 0 }).Count
        if ($count -gt 0) { break }
      }
      Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
      if ($count -gt 0) {
        $restarted = $true
        $restartMode = 'interactive-task'
      }
    } catch {
      Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    }
    if (-not $restarted) {
      try {
        Start-Process -FilePath $exe -ArgumentList $chromeArgs
        Start-Sleep -Seconds 4
        $restarted = @(Get-Process chrome -ErrorAction SilentlyContinue |
          Where-Object { $_.SessionId -ne 0 }).Count -gt 0
        if ($restarted) { $restartMode = 'start-process' }
      } catch {
        $restartMode = 'failed'
      }
    }
  }
  [pscustomobject]@{
    ok = $true
    leveldb = $ls
    backup = $backup
    restarted = $restarted
    restart_mode = $restartMode
  } | ConvertTo-Json -Compress
  exit 0
} catch {
  $message = $_.Exception.Message
  if ($swapped -and $backup -and (Test-Path -LiteralPath $backup)) {
    try {
      if ($ls -and (Test-Path -LiteralPath $ls)) {
        Remove-Item -LiteralPath $ls -Recurse -Force
      }
      if ($ls) { New-Item -ItemType Directory -Force -Path $ls | Out-Null }
      Copy-Item -Path (Join-Path $backup '*') -Destination $ls -Force -Recurse
      $message = "$message (original restored from $backup)"
    } catch {
      $message = "$message (restore failed: $($_.Exception.Message))"
    }
  }
  [Console]::Error.WriteLine($message)
  exit 1
}
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--only",
        nargs="*",
        default=None,
        help="Station numbers or names, e.g. 3 'Station 14'. Default: all enabled.",
    )
    parser.add_argument(
        "--exclude",
        nargs="*",
        default=["16"],
        help="Station numbers or names to skip. Default: 16.",
    )
    parser.add_argument(
        "--include-16",
        action="store_true",
        help="Override the default Station 16 exclusion.",
    )
    parser.add_argument("--concurrency", type=int, default=3)
    return parser.parse_args()


def station_number(record: dict[str, Any]) -> int:
    match = re.search(r"(\d+)\s*$", str(record.get("display_name", "")))
    return int(match.group(1)) if match else 9999


def normalize(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(value).lower())


def selected(record: dict[str, Any], terms: list[str]) -> bool:
    if not terms:
        return False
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


def node_path() -> str:
    found = shutil.which("node")
    if found:
        return found
    fallback = Path(r"C:\Program Files\nodejs\node.exe")
    if fallback.exists():
        return str(fallback)
    raise RuntimeError("Node.js was not found on PATH")


def validate_settings() -> dict[str, Any]:
    if not SETTINGS_PATH.exists():
        raise RuntimeError(
            f"settings file not found: {SETTINGS_PATH}. Copy "
            "backend/tools/newtab/newtab-settings.example.json there and fill "
            "it with values from your own Chrome profile."
        )
    doc = json.loads(SETTINGS_PATH.read_text("utf-8"))
    values = doc.get("values", doc)
    missing = [key for key in REQUIRED_KEYS if key not in values]
    if missing:
        raise RuntimeError(f"settings file is missing keys: {', '.join(missing)}")
    json.loads(values["Bookmarks"])  # must be valid JSON
    return doc


def run_merge(db_dir: Path) -> dict[str, Any]:
    node = node_path()
    tool = TOOL_DIR / "merge.js"
    result = subprocess.run(
        [node, str(tool), str(db_dir), str(SETTINGS_PATH)],
        cwd=str(TOOL_DIR),
        capture_output=True,
        text=True,
        timeout=180,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"LevelDB merge failed: {detail}")
    lines = [line for line in result.stdout.splitlines() if line.strip().startswith("{")]
    if not lines:
        raise RuntimeError(f"LevelDB merge produced no result: {result.stdout!r}")
    payload = json.loads(lines[-1])
    if not payload.get("ok"):
        raise RuntimeError(f"LevelDB verification failed: {payload}")
    return payload


def parse_json_output(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        text = line.strip().lstrip("\ufeff")
        if text.startswith("{") and text.endswith("}"):
            return json.loads(text)
    raise RuntimeError(f"expected JSON output, got: {stdout!r}")


async def run_ps(conn: asyncssh.SSHClientConnection, script: str, timeout: float) -> str:
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    result = await conn.run(
        f"powershell -NoProfile -ExecutionPolicy Bypass -EncodedCommand {encoded}",
        timeout=timeout,
        check=False,
    )
    stdout = result.stdout or ""
    stderr = result.stderr or ""
    if result.exit_status != 0:
        detail = stderr.strip() or stdout.strip() or f"exit status {result.exit_status}"
        raise RuntimeError(detail)
    return stdout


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


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name)


async def apply_host(
    record: dict[str, Any],
    config: AppConfig,
    secrets: SecretsStore,
    semaphore: asyncio.Semaphore,
    position: int,
    total: int,
) -> dict[str, Any]:
    name = str(record.get("display_name", record.get("id")))
    label = f"[{position}/{total}] {name}"
    async with semaphore:
        started = time.time()
        local_dir = WORK_ROOT / safe_name(name)
        result: dict[str, Any] = {
            "station": name,
            "host": record.get("host"),
            "host_id": record.get("id"),
        }
        try:
            local_dir.mkdir(parents=True, exist_ok=True)
            before_zip = local_dir / "before.zip"
            after_zip = local_dir / "after.zip"
            db_dir = local_dir / "db"
            for stale in (before_zip, after_zip):
                stale.unlink(missing_ok=True)
            shutil.rmtree(db_dir, ignore_errors=True)

            print(f"{label}: connecting")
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
                            f"{label}: connect attempt {attempt} failed "
                            f"({type(error).__name__}: {error}); retrying"
                        )
                        await asyncio.sleep(2)
            if conn is None:
                raise last_error or RuntimeError("SSH connection failed")
            async with conn:
                print(f"{label}: stopping Chrome and backing up Local Storage")
                prep = parse_json_output(await run_ps(conn, PREP_PS, 240))
                result["prep"] = prep
                print(
                    f"{label}: prep ok (profile={prep.get('profile_name')}, "
                    f"chrome_was_running={prep.get('was_running')}, "
                    f"extension_installed={prep.get('extension_installed')})"
                )

                sftp = await conn.start_sftp_client()
                try:
                    remote_before = str(prep["zip"]).replace("\\", "/")
                    remote_after = remote_before.replace(
                        "leveldb-before.zip", "leveldb-after.zip"
                    )
                    await asyncio.wait_for(sftp.get(remote_before, str(before_zip)), 180)
                    print(f"{label}: downloaded {before_zip.stat().st_size:,} bytes")

                    db_dir.mkdir(parents=True, exist_ok=True)
                    with zipfile.ZipFile(before_zip) as archive:
                        archive.extractall(db_dir)
                    merge = run_merge(db_dir)
                    result["merge"] = merge

                    with zipfile.ZipFile(after_zip, "w", zipfile.ZIP_DEFLATED) as archive:
                        for item in sorted(db_dir.iterdir()):
                            if item.is_file() and item.name != "LOCK":
                                archive.write(item, item.name)
                    print(
                        f"{label}: merged {len(merge.get('updated_keys', []))} keys "
                        f"({after_zip.stat().st_size:,} bytes), uploading"
                    )
                    await asyncio.wait_for(sftp.put(str(after_zip), remote_after), 180)
                finally:
                    sftp.exit()

                print(f"{label}: swapping database and restarting Chrome")
                finalize = parse_json_output(await run_ps(conn, FINALIZE_PS, 240))
                result["finalize"] = finalize
                result["ok"] = True
                elapsed = round(time.time() - started, 1)
                result["seconds"] = elapsed
                print(
                    f"{label}: done in {elapsed}s "
                    f"(backup={finalize.get('backup')}, restarted={finalize.get('restarted')})"
                )
                return result
        except Exception as error:  # noqa: BLE001 - report per station
            result["ok"] = False
            result["error"] = str(error)
            result["seconds"] = round(time.time() - started, 1)
            print(f"{label}: FAILED - {error}")
            return result


async def main() -> int:
    args = parse_args()
    config = AppConfig()
    secrets = SecretsStore(config.secrets_path, config.master_key)
    inventory = InventoryStore(config.inventory_path, config.default_settings())

    doc = validate_settings()
    values = doc.get("values", doc)
    print(
        f"Loaded {len(values)} settings keys for extension "
        f"{doc.get('extension_id', 'koccgpapcmnpikpnelhoiopakandghpc')}"
    )

    if not (TOOL_DIR / "node_modules" / "classic-level").exists():
        raise RuntimeError(
            f"classic-level is not installed in {TOOL_DIR}; run npm install there"
        )

    exclude_terms = list(args.exclude)
    if args.include_16:
        exclude_terms = [term for term in exclude_terms if str(term).strip() not in {"16", "Station 16"}]

    records = [rec for rec in inventory.hosts() if rec.get("enabled", True)]
    records.sort(key=station_number)
    if args.only:
        records = [rec for rec in records if selected(rec, args.only)]
    if exclude_terms:
        records = [rec for rec in records if not selected(rec, exclude_terms)]

    if not records:
        print("No stations matched the selection.")
        return 1

    skipped = [rec for rec in inventory.hosts() if rec.get("enabled", True) and selected(rec, exclude_terms)]
    for rec in sorted(skipped, key=station_number):
        print(f"Skipping {rec.get('display_name')} (excluded)")

    print(f"Applying to {len(records)} station(s) with concurrency={args.concurrency}")
    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    tasks = [
        apply_host(rec, config, secrets, semaphore, index, len(records))
        for index, rec in enumerate(records, start=1)
    ]
    results = await asyncio.gather(*tasks)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    log_path = BACKEND_DIR / "data" / f"newtab-apply-{stamp}.json"
    log_path.write_text(
        json.dumps(
            {
                "started_at": stamp,
                "settings_source": str(SETTINGS_PATH),
                "results": results,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    successes = [item for item in results if item.get("ok")]
    failures = [item for item in results if not item.get("ok")]
    print("\nSummary")
    print(f"  succeeded: {len(successes)}")
    print(f"  failed:    {len(failures)}")
    print(f"  log:       {log_path}")
    if failures:
        for item in failures:
            print(f"  - {item['station']}: {item.get('error')}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
