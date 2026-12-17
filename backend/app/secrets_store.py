from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken


class SecretsStore:
    """Encrypted at-rest store for per-host passwords / key passphrases.

    Values are encrypted with AES (Fernet) derived from the configured master key.
    Only ciphertext touches disk; plaintext exists only in memory on demand.
    """

    def __init__(self, path: Path, master_key: str):
        key = base64.urlsafe_b64encode(hashlib.sha256(master_key.encode("utf-8")).digest())
        self._fernet = Fernet(key)
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            if isinstance(raw, dict):
                self._data = {str(k): str(v) for k, v in raw.items()}
        except Exception:
            self._data = {}

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), "utf-8")
        os.replace(tmp, self.path)

    def set(self, key: str, value: str) -> None:
        with self._lock:
            self._data[key] = self._fernet.encrypt(value.encode("utf-8")).decode("ascii")
            self._persist()

    def get(self, key: Optional[str]) -> Optional[str]:
        if not key:
            return None
        with self._lock:
            token = self._data.get(key)
        if not token:
            return None
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken:
            return None

    def has(self, key: Optional[str]) -> bool:
        return bool(key) and key in self._data

    def delete(self, key: str) -> None:
        with self._lock:
            if key in self._data:
                del self._data[key]
                self._persist()

    def delete_prefix(self, prefix: str) -> None:
        with self._lock:
            keys = [k for k in self._data if k.startswith(prefix)]
            if keys:
                for k in keys:
                    del self._data[k]
                self._persist()

    def export_tokens(self, keys: Optional[list[str]] = None) -> dict[str, str]:
        with self._lock:
            if keys is None:
                return dict(self._data)
            return {k: v for k, v in self._data.items() if k in keys}

    def import_tokens(self, tokens: dict[str, str]) -> None:
        with self._lock:
            for k, v in tokens.items():
                if isinstance(k, str) and isinstance(v, str):
                    self._data[k] = v
            self._persist()
