from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException

from app.context import ctx
from app.models import ImportPayload
from app.security import require_user
from app.serializers import host_public
from app.store.inventory import now_iso

router = APIRouter(prefix="/api/inventory", tags=["inventory"], dependencies=[Depends(require_user)])


@router.get("/export")
async def export_inventory(include_secrets: bool = False) -> dict:
    hosts = ctx.inventory.hosts()
    settings = ctx.inventory.settings()
    if include_secrets:
        refs: list[str] = []
        for rec in hosts:
            auth = rec.get("auth") or {}
            for key in ("secret_ref", "passphrase_ref"):
                ref = auth.get(key)
                if ref:
                    refs.append(ref)
        return {
            "version": 1,
            "settings": settings,
            "hosts": hosts,
            "secrets": ctx.secrets.export_tokens(refs),
        }
    return {
        "version": 1,
        "settings": settings,
        "hosts": [host_public(rec, ctx.secrets) for rec in hosts],
    }


def _normalize(raw: dict) -> dict:
    timestamp = now_iso()
    host_id = raw.get("id") or uuid.uuid4().hex
    if isinstance(raw.get("auth"), dict):
        auth = dict(raw["auth"])
        auth.setdefault("type", raw.get("auth_type", "password"))
    else:
        auth = {"type": raw.get("auth_type", "password"), "key_path": raw.get("key_path")}
    return {
        "id": host_id,
        "display_name": raw.get("display_name") or raw.get("host") or "host",
        "notes": raw.get("notes", ""),
        "host": raw.get("host", ""),
        "port": int(raw.get("port", 22)),
        "username": raw.get("username", ""),
        "auth": auth,
        "shell": raw.get("shell", "powershell"),
        "tags": raw.get("tags", []),
        "enabled": bool(raw.get("enabled", True)),
        "last_status": raw.get("last_status", "unknown"),
        "last_seen_at": raw.get("last_seen_at"),
        "created_at": raw.get("created_at") or timestamp,
        "updated_at": raw.get("updated_at") or timestamp,
    }


@router.post("/import")
async def import_inventory(payload: ImportPayload, merge: bool = False) -> dict:
    if not isinstance(payload.hosts, list):
        raise HTTPException(status_code=400, detail="Invalid inventory payload")
    records = [_normalize(raw) for raw in payload.hosts if isinstance(raw, dict)]

    if payload.secrets:
        ctx.secrets.import_tokens(payload.secrets)

    if merge:
        by_id = {rec["id"]: rec for rec in ctx.inventory.hosts()}
        for rec in records:
            by_id[rec["id"]] = rec
        records = list(by_id.values())
        if payload.settings:
            await ctx.inventory.update_settings(payload.settings)
        await ctx.inventory.replace_all(records)
    else:
        await ctx.inventory.replace_all(records, payload.settings)

    return {"ok": True, "count": len(records)}
