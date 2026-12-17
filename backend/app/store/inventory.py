from __future__ import annotations

import asyncio
import copy
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class InventoryStore:
    """JSON-backed inventory with atomic writes and an asyncio write lock."""

    def __init__(self, path: Path, default_settings: dict):
        self.path = path
        self._lock = asyncio.Lock()
        self._default_settings = default_settings
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text("utf-8"))
                if isinstance(data, dict):
                    data.setdefault("version", 1)
                    data.setdefault("hosts", [])
                    if not isinstance(data.get("settings"), dict):
                        data["settings"] = copy.deepcopy(self._default_settings)
                    else:
                        merged = copy.deepcopy(self._default_settings)
                        merged.update(data["settings"])
                        data["settings"] = merged
                    return data
            except Exception:
                pass
        data = {
            "version": 1,
            "settings": copy.deepcopy(self._default_settings),
            "hosts": [],
        }
        self._write(data)
        return data

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), "utf-8")
        os.replace(tmp, self.path)

    def _persist(self) -> None:
        self._write(self._data)

    def hosts(self) -> list[dict]:
        return copy.deepcopy(self._data.get("hosts", []))

    def get(self, host_id: str) -> Optional[dict]:
        for rec in self._data.get("hosts", []):
            if rec.get("id") == host_id:
                return copy.deepcopy(rec)
        return None

    def settings(self) -> dict:
        return copy.deepcopy(self._data.get("settings", self._default_settings))

    async def update_settings(self, patch: dict) -> dict:
        async with self._lock:
            settings = self._data.setdefault("settings", copy.deepcopy(self._default_settings))
            for key, value in patch.items():
                if value is not None:
                    settings[key] = value
            self._persist()
            return copy.deepcopy(settings)

    async def add_host(self, record: dict) -> dict:
        async with self._lock:
            self._data.setdefault("hosts", []).append(record)
            self._persist()
            return copy.deepcopy(record)

    async def update_host(self, host_id: str, patch: dict) -> Optional[dict]:
        async with self._lock:
            for rec in self._data.get("hosts", []):
                if rec.get("id") == host_id:
                    rec.update({k: v for k, v in patch.items() if v is not None})
                    rec["updated_at"] = now_iso()
                    self._persist()
                    return copy.deepcopy(rec)
        return None

    async def delete_host(self, host_id: str) -> bool:
        async with self._lock:
            hosts = self._data.get("hosts", [])
            remaining = [r for r in hosts if r.get("id") != host_id]
            if len(remaining) == len(hosts):
                return False
            self._data["hosts"] = remaining
            self._persist()
            return True

    async def set_status(self, host_id: str, status: str, persist: bool = False) -> None:
        for rec in self._data.get("hosts", []):
            if rec.get("id") == host_id:
                rec["last_status"] = status
                if status in ("online", "offline"):
                    rec["last_seen_at"] = now_iso()
                if persist:
                    self._persist()
                return

    async def replace_all(self, hosts: list[dict], settings: Optional[dict] = None) -> None:
        async with self._lock:
            self._data["hosts"] = hosts
            if settings is not None:
                self._data["settings"] = settings
            self._persist()
