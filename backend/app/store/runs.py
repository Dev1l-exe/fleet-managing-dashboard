from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional


class RunsStore:
    """Persists each execution run as an individual JSON file."""

    def __init__(self, directory: Path):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, run_id: str) -> Path:
        return self.dir / f"{run_id}.json"

    def save(self, run: dict) -> None:
        path = self._path(run["id"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(run, indent=2), "utf-8")
        os.replace(tmp, path)

    def get(self, run_id: str) -> Optional[dict]:
        path = self._path(run_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text("utf-8"))
        except Exception:
            return None

    def list(self, limit: int = 50) -> list[dict]:
        runs: list[dict] = []
        for path in self.dir.glob("*.json"):
            try:
                runs.append(json.loads(path.read_text("utf-8")))
            except Exception:
                continue
        runs.sort(key=lambda r: r.get("created_at", ""), reverse=True)
        return runs[:limit]

    def clear(self, skip_ids: Optional[set[str]] = None) -> int:
        skip = skip_ids or set()
        deleted = 0
        for path in self.dir.glob("*.json"):
            if path.stem in skip:
                continue
            try:
                path.unlink()
                deleted += 1
            except OSError:
                continue
        return deleted
