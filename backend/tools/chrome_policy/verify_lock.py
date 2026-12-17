#!/usr/bin/env python
"""Verify the Fleet Chrome lock policy on station Chrome profiles."""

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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from apply_lock import (  # noqa: E402
    ALLOWED_EXTENSIONS,
    BLOCK_SITE_EXTENSIONS,
    FORCE_INSTALL_EXTENSIONS,
)

DATA_DIR = BACKEND_DIR / "data"
EXPECTED_TOP = {
    "BrowserAddPersonEnabled": 0,
    "BrowserGuestModeEnabled": 0,
    "ExtensionDeveloperModeSettings": 1,
    "SafeBrowsingProtectionLevel": 1,
}
EXPECTED_FORCE = [
    f"{extension_id};https://clients2.google.com/service/update2/crx"
    for extension_id in FORCE_INSTALL_EXTENSIONS
]
BLOCK_REASON = 65536

VERIFY_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
$policyPath = 'HKLM:\SOFTWARE\Policies\Google\Chrome'
$out = [ordered]@{
  hostname = $env:COMPUTERNAME
  policy_exists = (Test-Path -LiteralPath $policyPath)
  top = [ordered]@{}
  allowlist = [ordered]@{}
  forcelist = [ordered]@{}
  blocklist = [ordered]@{}
  chrome_count = 0
  chrome_sessions = @()
  proxy = [ordered]@{ marker = $false; thumbprint = ''; ca_installed = $false }
  profiles = @()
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

$out.top = Read-PolicyMap $policyPath
$out.allowlist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallAllowlist')
$out.forcelist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallForcelist')
$out.blocklist = Read-PolicyMap (Join-Path $policyPath 'ExtensionInstallBlocklist')

$procs = @(Get-Process chrome -ErrorAction SilentlyContinue)
$out.chrome_count = $procs.Count
$out.chrome_sessions = @($procs | ForEach-Object { $_.SessionId } | Select-Object -Unique)

$markerPath = 'C:\ProgramData\Fleet\proxy-setup.json'
$out.proxy.marker = Test-Path -LiteralPath $markerPath
if ($out.proxy.marker) {
  try {
    $marker = Get-Content -LiteralPath $markerPath -Raw | ConvertFrom-Json
    if ($marker.thumbprint) { $out.proxy.thumbprint = [string]$marker.thumbprint }
  } catch {}
}
if ($out.proxy.thumbprint) {
  $out.proxy.ca_installed = [bool](Get-ChildItem Cert:\LocalMachine\Root -ErrorAction SilentlyContinue |
    Where-Object { $_.Thumbprint -eq $out.proxy.thumbprint })
}

$ud = Join-Path $env:LOCALAPPDATA 'Google\Chrome\User Data'
$activeProfile = ''
$statePath = Join-Path $ud 'Local State'
if (Test-Path -LiteralPath $statePath) {
  try {
    $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    if ($state.profile.last_used) { $activeProfile = [string]$state.profile.last_used }
  } catch {}
}

Get-ChildItem -LiteralPath $ud -Directory -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -eq 'Default' -or $_.Name -like 'Profile *' } |
  ForEach-Object {
    $profile = $_
    $settings = [ordered]@{}
    foreach ($fname in @('Preferences', 'Secure Preferences')) {
      $file = Join-Path $profile.FullName $fname
      if (-not (Test-Path -LiteralPath $file)) { continue }
      try {
        $json = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
        if ($json.extensions.settings) {
          foreach ($prop in $json.extensions.settings.PSObject.Properties) {
            $reasons = @()
            if ($null -ne $prop.Value.disable_reasons) {
              $reasons = @($prop.Value.disable_reasons)
            }
            $settings[$prop.Name] = [pscustomobject]@{
              id = $prop.Name
              name = $prop.Value.manifest.name
              version = $prop.Value.manifest.version
              location = $prop.Value.location
              disable_reasons = $reasons
            }
          }
        }
      } catch {}
    }
    $out.profiles += [pscustomobject]@{
      name = $profile.Name
      active = ($profile.Name -eq $activeProfile)
      extensions = @($settings.Values)
    }
  }

$out | ConvertTo-Json -Depth 10 -Compress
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


def list_values(mapping: dict[str, Any]) -> list[str]:
    return sorted(str(value) for value in (mapping or {}).values())


def reasons_for(extension: dict[str, Any]) -> list[int]:
    reasons = extension.get("disable_reasons")
    if reasons is None:
        return []
    if isinstance(reasons, (int, str)):
        reasons = [reasons]
    result: list[int] = []
    for reason in reasons:
        try:
            result.append(int(reason))
        except (TypeError, ValueError):
            continue
    return result


async def verify_host(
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
                encoded = base64.b64encode(VERIFY_PS.encode("utf-16-le")).decode("ascii")
                result = await conn.run(
                    "powershell -NoProfile -ExecutionPolicy Bypass "
                    f"-EncodedCommand {encoded}",
                    timeout=120,
                    check=False,
                )
                if result.exit_status != 0:
                    detail = (result.stderr or result.stdout or "").strip()
                    raise RuntimeError(detail or f"exit status {result.exit_status}")
                payload = parse_json_output(result.stdout or "")

            errors: list[str] = []
            warnings: list[str] = []

            top = payload.get("top") or {}
            for key, expected in EXPECTED_TOP.items():
                try:
                    actual = int(top.get(key))
                except (TypeError, ValueError):
                    actual = None
                if actual != expected:
                    errors.append(f"{key}={top.get(key)} expected {expected}")

            allowlist = list_values(payload.get("allowlist") or {})
            if allowlist != sorted(ALLOWED_EXTENSIONS):
                errors.append(f"allowlist has {len(allowlist)} entries")

            forcelist = list_values(payload.get("forcelist") or {})
            if forcelist != sorted(EXPECTED_FORCE):
                errors.append(f"forcelist has {len(forcelist)} entries")

            blocklist = list_values(payload.get("blocklist") or {})
            if "*" not in blocklist:
                errors.append("blocklist does not contain '*'")

            if str(top.get("ProxyMode")) != "pac_script":
                errors.append(f"ProxyMode={top.get('ProxyMode')} expected pac_script")
            if not str(top.get("ProxyPacUrl") or "").endswith("/fleet.pac"):
                errors.append(f"ProxyPacUrl={top.get('ProxyPacUrl')}")
            try:
                pac_mandatory = int(top.get("ProxyPacMandatory"))
            except (TypeError, ValueError):
                pac_mandatory = None
            if pac_mandatory != 0:
                errors.append(f"ProxyPacMandatory={top.get('ProxyPacMandatory')} expected 0")
            if str(top.get("DnsOverHttpsMode")) != "off":
                errors.append(f"DnsOverHttpsMode={top.get('DnsOverHttpsMode')} expected off")
            try:
                quic_allowed = int(top.get("QuicAllowed"))
            except (TypeError, ValueError):
                quic_allowed = None
            if quic_allowed != 0:
                errors.append(f"QuicAllowed={top.get('QuicAllowed')} expected 0")
            proxy = payload.get("proxy") or {}
            if not proxy.get("marker"):
                errors.append("proxy setup marker missing")
            elif not proxy.get("ca_installed"):
                errors.append("proxy CA is not in the machine root store")

            active_profile = None
            for profile in payload.get("profiles") or []:
                if profile.get("active"):
                    active_profile = profile
                    break
            if active_profile is None and payload.get("profiles"):
                active_profile = payload["profiles"][0]
            if active_profile is None:
                errors.append("no Chrome profile found")
                extensions: dict[str, dict[str, Any]] = {}
            else:
                extensions = {
                    str(ext.get("id")): ext
                    for ext in (active_profile.get("extensions") or [])
                    if ext.get("id")
                }

            missing: list[str] = []
            disabled: list[str] = []
            for extension_id in ALLOWED_EXTENSIONS:
                extension = extensions.get(extension_id)
                if extension is None:
                    missing.append(extension_id)
                    continue
                if BLOCK_REASON in reasons_for(extension):
                    disabled.append(extension_id)
            if missing:
                errors.append(f"approved extensions missing: {', '.join(missing)}")
            if disabled:
                errors.append(f"approved extensions disabled: {', '.join(disabled)}")

            for extension_id in BLOCK_SITE_EXTENSIONS:
                extension = extensions.get(extension_id)
                if extension is None:
                    continue
                installed = bool(
                    extension.get("name")
                    or extension.get("path")
                    or extension.get("location") is not None
                )
                if installed and BLOCK_REASON not in reasons_for(extension):
                    errors.append(
                        f"Block Site extension still active: {extension_id}"
                    )

            opencode = extensions.get("mfnicocicmmlkpjnaffgihfjhdgjkdjg")
            # Secure Preferences can keep a stub entry for an extension that is
            # no longer installed. Only warn when the entry has real data.
            opencode_installed = bool(
                opencode
                and (
                    opencode.get("name")
                    or opencode.get("path")
                    or opencode.get("location") is not None
                )
            )
            if opencode_installed and BLOCK_REASON not in reasons_for(opencode):
                warnings.append("OpenCode Browse is not blocked yet")

            payload.update(
                {
                    "station": name,
                    "host": record.get("host"),
                    "ok": not errors,
                    "errors": errors,
                    "warnings": warnings,
                    "profile": active_profile.get("name") if active_profile else None,
                    "extension_count": len(extensions),
                    "opencode_blocked": bool(
                        opencode_installed and BLOCK_REASON in reasons_for(opencode)
                    ),
                    "seconds": round(time.time() - started, 1),
                }
            )
            state = "OK" if payload["ok"] else "FAILED"
            print(
                f"{name}: {state} (profile={payload['profile']}, "
                f"chrome={payload.get('chrome_count')}, "
                f"extensions={payload['extension_count']}, "
                f"opencode_blocked={payload['opencode_blocked']}, "
                f"{payload['seconds']}s)"
            )
            for error in errors:
                print(f"  ! {error}")
            for warning in warnings:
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
    parser.add_argument("--concurrency", type=int, default=5)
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

    print(f"Verifying {len(records)} station(s) with concurrency={args.concurrency}")
    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    results = await asyncio.gather(
        *(verify_host(rec, config, secrets, semaphore) for rec in records)
    )

    failures = [item for item in results if not item.get("ok")]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = DATA_DIR / f"chrome-lock-verify-{time.strftime('%Y%m%d-%H%M%S')}.json"
    log_path.write_text(json.dumps({"results": results}, indent=2), "utf-8")
    print(f"\nVerified: {len(results) - len(failures)}  Failed: {len(failures)}")
    print(f"Log: {log_path}")
    for item in failures:
        print(f"  - {item['station']}: {item.get('error') or item.get('errors')}")
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
