#!/usr/bin/env python
"""Read back A New Homepage settings from station Chrome profiles."""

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
WORK_ROOT = Path(tempfile.gettempdir()) / "fleet-newtab-verify"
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

VERIFY_PS = r"""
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

  $dir = Join-Path $env:ProgramData 'Fleet\newtab-verify'
  $zip = Join-Path $env:ProgramData 'Fleet\newtab-verify.zip'
  if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force }
  if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $copyErrors = @()
  Get-ChildItem -LiteralPath $ls -File | Where-Object { $_.Name -ne 'LOCK' } | ForEach-Object {
    try {
      Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $dir $_.Name) -Force -ErrorAction Stop
    } catch {
      $copyErrors += $_.Name
    }
  }
  if (-not (Test-Path -LiteralPath (Join-Path $dir 'CURRENT'))) {
    throw "Could not copy CURRENT from $ls"
  }
  Compress-Archive -Path (Join-Path $dir '*') -DestinationPath $zip -Force
  $procs = @(Get-Process chrome -ErrorAction SilentlyContinue)
  [pscustomobject]@{
    hostname = $env:COMPUTERNAME
    profile = $profileName
    leveldb = $ls
    zip = $zip
    copy_errors = $copyErrors
    chrome_count = $procs.Count
    chrome_sessions = @($procs | ForEach-Object { $_.SessionId } | Select-Object -Unique)
  } | ConvertTo-Json -Depth 4 -Compress
  exit 0
} catch {
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", default=None)
    parser.add_argument("--exclude", nargs="*", default=["16"])
    parser.add_argument("--concurrency", type=int, default=4)
    return parser.parse_args()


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


def node_path() -> str:
    found = shutil.which("node")
    if found:
        return found
    fallback = Path(r"C:\Program Files\nodejs\node.exe")
    if fallback.exists():
        return str(fallback)
    raise RuntimeError("Node.js was not found on PATH")


def dump_values(db_dir: Path) -> dict[str, str]:
    result = subprocess.run(
        [node_path(), str(TOOL_DIR / "dump.js"), str(db_dir)],
        cwd=str(TOOL_DIR),
        capture_output=True,
        text=True,
        timeout=180,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "").strip())
    lines = [line for line in result.stdout.splitlines() if line.strip().startswith("{")]
    if not lines:
        raise RuntimeError(f"dump produced no JSON: {result.stdout!r}")
    return json.loads(lines[-1])


async def verify_host(
    record: dict[str, Any],
    config: AppConfig,
    secrets: SecretsStore,
    expected: dict[str, str],
    semaphore: asyncio.Semaphore,
) -> dict[str, Any]:
    name = str(record.get("display_name", record.get("id")))
    async with semaphore:
        started = time.time()
        local_dir = WORK_ROOT / re.sub(r"[^A-Za-z0-9._-]+", "-", name)
        local_zip = local_dir / "verify.zip"
        db_dir = local_dir / "db"
        try:
            shutil.rmtree(local_dir, ignore_errors=True)
            local_dir.mkdir(parents=True, exist_ok=True)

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
                encoded = base64.b64encode(VERIFY_PS.encode("utf-16-le")).decode("ascii")
                result = await conn.run(
                    "powershell -NoProfile -ExecutionPolicy Bypass "
                    f"-EncodedCommand {encoded}",
                    timeout=180,
                    check=False,
                )
                if result.exit_status != 0:
                    detail = (result.stderr or result.stdout or "").strip()
                    raise RuntimeError(detail or f"exit status {result.exit_status}")
                prep = parse_json_output(result.stdout or "")

                sftp = await conn.start_sftp_client()
                try:
                    remote_zip = str(prep["zip"]).replace("\\", "/")
                    await asyncio.wait_for(sftp.get(remote_zip, str(local_zip)), 180)
                finally:
                    sftp.exit()

                db_dir.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(local_zip) as archive:
                    archive.extractall(db_dir)
                actual = dump_values(db_dir)

                missing = [key for key in REQUIRED_KEYS if key not in actual]
                mismatches = [
                    key
                    for key in REQUIRED_KEYS
                    if key in actual and actual[key] != expected[key]
                ]
                ok = not missing and not mismatches
                payload = {
                    "station": name,
                    "host": record.get("host"),
                    "ok": ok,
                    "profile": prep.get("profile"),
                    "chrome_count": prep.get("chrome_count"),
                    "chrome_sessions": prep.get("chrome_sessions"),
                    "copy_errors": prep.get("copy_errors"),
                    "missing": missing,
                    "mismatches": mismatches,
                    "seconds": round(time.time() - started, 1),
                }
                if ok:
                    print(
                        f"{name}: OK (profile={prep.get('profile')}, "
                        f"chrome={prep.get('chrome_count')}, {payload['seconds']}s)"
                    )
                else:
                    print(
                        f"{name}: MISMATCH (profile={prep.get('profile')}, "
                        f"missing={missing}, mismatches={mismatches})"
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
        finally:
            shutil.rmtree(local_dir, ignore_errors=True)


async def main() -> int:
    args = parse_args()
    config = AppConfig()
    secrets = SecretsStore(config.secrets_path, config.master_key)
    inventory = InventoryStore(config.inventory_path, config.default_settings())
    if not SETTINGS_PATH.exists():
        raise RuntimeError(
            f"settings file not found: {SETTINGS_PATH}. Copy "
            "backend/tools/newtab/newtab-settings.example.json there and fill "
            "it with values from your own Chrome profile."
        )
    doc = json.loads(SETTINGS_PATH.read_text("utf-8"))
    expected = doc.get("values", doc)

    records = [rec for rec in inventory.hosts() if rec.get("enabled", True)]
    if args.only:
        records = [rec for rec in records if selected(rec, args.only)]
    if args.exclude:
        records = [rec for rec in records if not selected(rec, args.exclude)]
    records.sort(key=station_number)
    if not records:
        print("No stations matched.")
        return 1

    print(f"Verifying {len(records)} station(s) with concurrency={args.concurrency}")
    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    results = await asyncio.gather(
        *(verify_host(rec, config, secrets, expected, semaphore) for rec in records)
    )

    ok = [item for item in results if item.get("ok")]
    bad = [item for item in results if not item.get("ok")]
    print(f"\nVerified: {len(ok)}  Failed: {len(bad)}")
    for item in bad:
        print(f"  - {item['station']}: {item.get('error') or item.get('missing') or item.get('mismatches')}")
    return 0 if not bad else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
