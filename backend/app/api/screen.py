from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, WebSocket

from app.context import ctx
from app.models import ScreenInput
from app.security import require_user

router = APIRouter(prefix="/api/hosts", tags=["screen"], dependencies=[Depends(require_user)])

WS_UNAUTHORIZED = 4401
WS_NOT_FOUND = 4404


def _handshake_username(websocket: WebSocket) -> str | None:
    try:
        return websocket.session.get("user")
    except Exception:  # noqa: BLE001
        return None


@router.get("/{host_id}/screen")
async def get_screen(host_id: str) -> dict:
    rec = ctx.inventory.get(host_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Host not found")
    screen = rec.get("screen") or {}
    reference = screen.get("password_ref")
    return {
        "enabled": bool(screen.get("enabled")),
        "port": int(screen.get("port", 5900)),
        "has_password": bool(reference and ctx.secrets.has(reference)),
        "active": ctx.screen.stats(host_id),
    }


@router.put("/{host_id}/screen")
async def update_screen(host_id: str, body: ScreenInput) -> dict:
    rec = ctx.inventory.get(host_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Host not found")

    screen = dict(rec.get("screen") or {})
    screen["enabled"] = bool(body.enabled)
    screen["port"] = int(body.port)

    if body.view_only_password is not None:
        reference = f"{host_id}:screen"
        if body.view_only_password == "":
            ctx.secrets.delete(reference)
            screen.pop("password_ref", None)
        else:
            # VNC authentication only uses the first eight characters.
            if not 4 <= len(body.view_only_password) <= 8:
                raise HTTPException(
                    status_code=400,
                    detail="View-only password must be 4 to 8 characters",
                )
            ctx.secrets.set(reference, body.view_only_password)
            screen["password_ref"] = reference

    updated = await ctx.inventory.update_host(host_id, {"screen": screen})
    if not updated:
        raise HTTPException(status_code=404, detail="Host not found")

    reference = screen.get("password_ref")
    return {
        "enabled": bool(screen.get("enabled")),
        "port": int(screen.get("port", 5900)),
        "has_password": bool(reference and ctx.secrets.has(reference)),
        "active": ctx.screen.stats(host_id),
    }


async def screen_websocket(websocket: WebSocket, host_id: str) -> None:
    """WebSocket entry point used by ``/ws/screen/{host_id}``."""
    if not _handshake_username(websocket):
        await websocket.accept()
        await websocket.close(code=WS_UNAUTHORIZED)
        return

    rec = ctx.inventory.get(host_id)
    if not rec:
        await websocket.accept()
        await websocket.close(code=WS_NOT_FOUND, reason="Host not found")
        return

    await ctx.screen.handle(websocket, rec)
