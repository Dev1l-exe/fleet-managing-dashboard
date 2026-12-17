from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.context import ctx
from app.models import ExecRequest
from app.security import require_user

router = APIRouter(prefix="/api/exec", tags=["exec"], dependencies=[Depends(require_user)])


@router.post("")
async def start_execution(body: ExecRequest) -> dict:
    if not body.script or not body.script.strip():
        raise HTTPException(status_code=400, detail="Script payload is empty")
    if not body.host_ids:
        raise HTTPException(status_code=400, detail="No hosts selected")
    for host_id in body.host_ids:
        if not ctx.inventory.get(host_id):
            raise HTTPException(status_code=404, detail=f"Host not found: {host_id}")
    try:
        run = await ctx.executor.start(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return run
