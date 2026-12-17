#!/usr/bin/env python
"""Apply the Fleet proxy policy to station browsers without touching Chrome lock values.

The dashboard's proxy rollout endpoint normally does this, but that code path
used to recreate the Chrome policy key (``New-Item -Force``), which deletes
every existing value including the Chrome lock. This tool reuses the corrected
setup script from :mod:`app.services.proxy` and runs it directly over SSH.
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
from app.services.proxy import ProxyService  # noqa: E402
from app.store.inventory import InventoryStore  # noqa: E402

DATA_DIR = BACKEND_DIR / "data"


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


async def apply_host(
    record: dict[str, Any],
    config: AppConfig,
    secrets: SecretsStore,
    script: str,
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
                except Exception as error:  # noqa: BLE001 - retry transient SSH failures
                    last_error = error
                    if attempt < 3:
                        await asyncio.sleep(2)
            if conn is None:
                raise last_error or RuntimeError("SSH connection failed")

            async with conn:
                encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
                result = await conn.run(
                    "powershell -NoProfile -ExecutionPolicy Bypass "
                    f"-EncodedCommand {encoded}",
                    timeout=180,
                    check=False,
                )
            output = (result.stdout or "").strip()
            errors = (result.stderr or "").strip()
            ok = result.exit_status == 0 and "fleet-proxy ok" in output.lower()
            payload = {
                "station": name,
                "host": record.get("host"),
                "ok": ok,
                "exit_status": result.exit_status,
                "output": output[-1000:],
                "error": errors[-1000:] if errors else None,
                "seconds": round(time.time() - started, 1),
            }
            print(
                f"{name}: {'ok' if ok else 'FAILED'} "
                f"(exit={result.exit_status}, {payload['seconds']}s)"
            )
            if not ok:
                print(f"  ! {errors or output[-500:]}")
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

    service = ProxyService(config, None, None)
    script = service.build_setup_script()
    print(
        f"Applying Fleet proxy policy to {len(records)} station(s) "
        f"with concurrency={args.concurrency} pac={service.pac_url}"
    )

    semaphore = asyncio.Semaphore(max(1, args.concurrency))
    results = await asyncio.gather(
        *(apply_host(rec, config, secrets, script, semaphore) for rec in records)
    )

    failures = [item for item in results if not item.get("ok")]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = DATA_DIR / f"proxy-policy-{time.strftime('%Y%m%d-%H%M%S')}.json"
    log_path.write_text(json.dumps({"results": results}, indent=2), "utf-8")

    print("\nSummary")
    print(f"  succeeded: {len(results) - len(failures)}")
    print(f"  failed:    {len(failures)}")
    print(f"  log:       {log_path}")
    for item in failures:
        print(f"  - {item['station']}: {item.get('error') or item.get('output')}")
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
