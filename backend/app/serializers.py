from __future__ import annotations


def host_public(rec: dict, secrets=None) -> dict:
    auth = rec.get("auth") or {}

    def _has(ref_key: str) -> bool:
        ref = auth.get(ref_key)
        if not ref:
            return False
        if secrets is None:
            return True
        return secrets.has(ref)

    return {
        "id": rec.get("id"),
        "display_name": rec.get("display_name") or rec.get("host"),
        "notes": rec.get("notes", ""),
        "host": rec.get("host"),
        "port": rec.get("port", 22),
        "username": rec.get("username"),
        "auth_type": auth.get("type", "password"),
        "key_path": auth.get("key_path"),
        "shell": rec.get("shell", "powershell"),
        "tags": rec.get("tags", []),
        "enabled": rec.get("enabled", True),
        "has_password": _has("secret_ref"),
        "has_passphrase": _has("passphrase_ref"),
        "screen": _screen(rec.get("screen") or {}, secrets),
        "last_status": rec.get("last_status", "unknown"),
        "last_seen_at": rec.get("last_seen_at"),
        "created_at": rec.get("created_at"),
        "updated_at": rec.get("updated_at"),
    }


def _screen(screen: dict, secrets=None) -> dict:
    reference = screen.get("password_ref")
    stored = bool(reference) and (secrets is None or secrets.has(reference))
    return {
        "enabled": bool(screen.get("enabled")),
        "port": int(screen.get("port", 5900)),
        "has_password": stored,
    }
