from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.context import ctx
from app.security import require_user

router = APIRouter(prefix="/api/runs", tags=["runs"], dependencies=[Depends(require_user)])


@router.get("")
async def list_runs(limit: int = 50) -> list[dict]:
    return ctx.executor.list(limit=max(1, min(limit, 500)))


@router.delete("")
async def clear_runs() -> dict:
    return {"deleted": await ctx.executor.clear_history()}


@router.get("/{run_id}")
async def get_run(run_id: str) -> dict:
    run = ctx.executor.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@router.post("/{run_id}/cancel")
async def cancel_run(run_id: str) -> dict:
    run = await ctx.executor.cancel(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run
