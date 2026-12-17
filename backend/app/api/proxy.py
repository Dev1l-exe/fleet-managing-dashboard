from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse

from app.context import ctx
from app.models import (
    ExecRequest,
    ProxyRolloutInput,
    ProxyVerifyInput,
    UnlockPasswordInput,
)
from app.security import require_proxy_token, require_user

router = APIRouter(
    prefix="/api/proxy",
    tags=["proxy"],
    dependencies=[Depends(require_user)],
)
internal_router = APIRouter(
    prefix="/api/internal/proxy",
    tags=["proxy-internal"],
    dependencies=[Depends(require_proxy_token)],
)


@router.get("/status")
async def proxy_status() -> dict:
    return await ctx.proxy.status()


@router.get("/ca")
async def proxy_ca() -> FileResponse:
    try:
        ctx.proxy.ensure_ready()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not prepare the proxy CA: {exc}") from exc
    path = ctx.config.proxy_ca_cert_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Proxy CA is not available")
    return FileResponse(
        path,
        media_type="application/x-x509-ca-cert",
        filename="fleet-proxy-ca.crt",
    )


@router.get("/setup-script")
async def proxy_setup_script() -> PlainTextResponse:
    try:
        script = ctx.proxy.build_setup_script()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return PlainTextResponse(script, media_type="text/plain")


@router.get("/uninstall-script")
async def proxy_uninstall_script() -> PlainTextResponse:
    try:
        script = ctx.proxy.build_uninstall_script()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return PlainTextResponse(script, media_type="text/plain")


@router.post("/rollout")
async def proxy_rollout(body: ProxyRolloutInput) -> dict:
    if body.host_ids is not None:
        host_ids: list[str] = []
        for host_id in body.host_ids:
            if host_id in host_ids:
                continue
            if not ctx.inventory.get(host_id):
                raise HTTPException(status_code=404, detail=f"Host not found: {host_id}")
            host_ids.append(host_id)
    else:
        host_ids = [h["id"] for h in ctx.inventory.hosts() if h.get("enabled", True)]
    if not host_ids:
        raise HTTPException(status_code=400, detail="No stations selected")

    try:
        script = (
            ctx.proxy.build_uninstall_script()
            if body.remove
            else ctx.proxy.build_setup_script()
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    request = ExecRequest(
        host_ids=host_ids,
        script=script,
        shell="powershell",
        mode="parallel",
        retries=1,
        timeout_seconds=300,
    )
    run = await ctx.executor.start(request)
    ctx.proxy.audit(
        "rollout",
        remove=bool(body.remove),
        hosts=len(host_ids),
        run_id=run["id"],
    )
    return run


@router.get("/unlock-password")
async def unlock_password_status() -> dict:
    return {"configured": ctx.proxy.has_unlock_password()}


@router.put("/unlock-password")
async def set_unlock_password(
    body: UnlockPasswordInput,
    user: str = Depends(require_user),
) -> dict:
    try:
        ctx.proxy.set_unlock_password(body.current_password, body.new_password, user=user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"configured": True}


@router.get("/audit")
async def proxy_audit(limit: int = Query(default=50, ge=1, le=500)) -> dict:
    return {"events": ctx.proxy.read_audit(limit)}


@internal_router.get("/domains")
async def internal_domains() -> dict:
    return ctx.proxy.state_payload()


@internal_router.post("/verify")
async def internal_verify(body: ProxyVerifyInput) -> dict:
    return ctx.proxy.verify_unlock(body.domain, body.client_ip, body.password)
