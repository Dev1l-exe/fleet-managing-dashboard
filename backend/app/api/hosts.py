from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException

from app.context import ctx
from app.models import HostInput, HostUpdate, TestHostInput
from app.security import require_user
from app.serializers import host_public
from app.services.ssh import SSHError
from app.store.inventory import now_iso

router = APIRouter(prefix="/api/hosts", tags=["hosts"], dependencies=[Depends(require_user)])


def _public(rec: dict) -> dict:
    return host_public(rec, ctx.secrets)


def _validate_input(body: HostInput) -> None:
    if not body.host.strip():
        raise HTTPException(status_code=400, detail="Host/IP is required")
    if not body.username.strip():
        raise HTTPException(status_code=400, detail="Username is required")
    if body.auth_type == "password" and not body.password:
        raise HTTPException(status_code=400, detail="Password is required for password auth")
    if body.auth_type == "key" and not body.key_path:
        raise HTTPException(status_code=400, detail="Key path is required for key auth")


@router.get("")
async def list_hosts() -> list[dict]:
    return [_public(rec) for rec in ctx.inventory.hosts()]


@router.post("")
async def create_host(body: HostInput) -> dict:
    _validate_input(body)
    host_id = uuid.uuid4().hex
    timestamp = now_iso()
    auth: dict = {"type": body.auth_type, "key_path": body.key_path}
    if body.password:
        ref = f"{host_id}:password"
        ctx.secrets.set(ref, body.password)
        auth["secret_ref"] = ref
    if body.key_passphrase:
        ref = f"{host_id}:passphrase"
        ctx.secrets.set(ref, body.key_passphrase)
        auth["passphrase_ref"] = ref

    record = {
        "id": host_id,
        "display_name": body.display_name.strip() or body.host.strip(),
        "notes": body.notes,
        "host": body.host.strip(),
        "port": int(body.port),
        "username": body.username.strip(),
        "auth": auth,
        "shell": body.shell,
        "tags": body.tags,
        "enabled": body.enabled,
        "last_status": "unknown",
        "last_seen_at": None,
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    created = await ctx.inventory.add_host(record)
    return _public(created)


@router.get("/{host_id}")
async def get_host(host_id: str) -> dict:
    rec = ctx.inventory.get(host_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Host not found")
    return _public(rec)


@router.put("/{host_id}")
async def update_host(host_id: str, body: HostUpdate) -> dict:
    rec = ctx.inventory.get(host_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Host not found")

    auth = dict(rec.get("auth") or {})
    patch: dict = {}
    for field in ("display_name", "notes", "host", "port", "username", "shell", "tags", "enabled"):
        value = getattr(body, field)
        if value is not None:
            patch[field] = value

    if body.auth_type is not None:
        auth["type"] = body.auth_type
    if body.key_path is not None:
        auth["key_path"] = body.key_path

    if body.password is not None:
        ref = f"{host_id}:password"
        if body.password == "":
            ctx.secrets.delete(ref)
            auth.pop("secret_ref", None)
        else:
            ctx.secrets.set(ref, body.password)
            auth["secret_ref"] = ref

    if body.key_passphrase is not None:
        ref = f"{host_id}:passphrase"
        if body.key_passphrase == "":
            ctx.secrets.delete(ref)
            auth.pop("passphrase_ref", None)
        else:
            ctx.secrets.set(ref, body.key_passphrase)
            auth["passphrase_ref"] = ref

    patch["auth"] = auth
    updated = await ctx.inventory.update_host(host_id, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="Host not found")
    return _public(updated)


@router.delete("/{host_id}")
async def delete_host(host_id: str) -> dict:
    removed = await ctx.inventory.delete_host(host_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Host not found")
    ctx.secrets.delete_prefix(f"{host_id}:")
    return {"ok": True}


@router.post("/{host_id}/test")
async def test_host(host_id: str) -> dict:
    rec = ctx.inventory.get(host_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Host not found")
    try:
        return await ctx.ssh.test_connection(rec)
    except SSHError as exc:
        return {"ok": False, "error": str(exc), "kind": exc.kind}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "kind": "error"}


@router.post("/test")
async def test_unsaved(body: TestHostInput) -> dict:
    auth: dict = {"type": body.auth_type, "key_path": body.key_path}
    if body.password:
        auth["password"] = body.password
    if body.key_passphrase:
        auth["passphrase"] = body.key_passphrase
    rec = {
        "id": "adhoc",
        "host": body.host,
        "port": body.port,
        "username": body.username,
        "auth": auth,
    }
    try:
        return await ctx.ssh.test_connection(rec)
    except SSHError as exc:
        return {"ok": False, "error": str(exc), "kind": exc.kind}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "kind": "error"}
