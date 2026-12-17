from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
from typing import Optional

from app.store.inventory import now_iso


class BlockStore:
    """JSON-backed store of fleet domain blocks with atomic writes."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = asyncio.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text("utf-8"))
                if isinstance(data, dict) and isinstance(data.get("blocks"), list):
                    data.setdefault("version", 1)
                    return data
            except Exception:
                pass
        data = {"version": 1, "blocks": []}
        self._write(data)
        return data

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), "utf-8")
        os.replace(tmp, self.path)

    def _persist(self) -> None:
        self._write(self._data)

    def list(self) -> list[dict]:
        return copy.deepcopy(self._data.get("blocks", []))

    def get(self, block_id: str) -> Optional[dict]:
        for block in self._data.get("blocks", []):
            if block.get("id") == block_id:
                return copy.deepcopy(block)
        return None

    def raw(self, block_id: str) -> Optional[dict]:
        for block in self._data.get("blocks", []):
            if block.get("id") == block_id:
                return block
        return None

    async def add(self, record: dict) -> dict:
        async with self._lock:
            self._data.setdefault("blocks", []).append(record)
            self._persist()
            return copy.deepcopy(record)

    async def update(self, block_id: str, patch: dict) -> Optional[dict]:
        async with self._lock:
            for block in self._data.get("blocks", []):
                if block.get("id") == block_id:
                    block.update(patch)
                    block["updated_at"] = now_iso()
                    self._persist()
                    return copy.deepcopy(block)
        return None

    async def delete(self, block_id: str) -> bool:
        async with self._lock:
            remaining = [b for b in self._data.get("blocks", []) if b.get("id") != block_id]
            if len(remaining) == len(self._data.get("blocks", [])):
                return False
            self._data["blocks"] = remaining
            self._persist()
            return True

    async def sync_hosts(self, block_id: str, nodes: list[dict]) -> Optional[dict]:
        async with self._lock:
            for block in self._data.get("blocks", []):
                if block.get("id") != block_id:
                    continue
                hosts = block.setdefault("hosts", {})
                for node in nodes:
                    host_id = node.get("host_id")
                    if not host_id:
                        continue
                    entry = hosts.setdefault(host_id, {})
                    entry["host_name"] = node.get("host_name") or entry.get("host_name", host_id)
                    entry["status"] = node.get("status", "pending")
                    entry["error"] = node.get("error")
                block["updated_at"] = now_iso()
                self._persist()
                return copy.deepcopy(block)
        return None
