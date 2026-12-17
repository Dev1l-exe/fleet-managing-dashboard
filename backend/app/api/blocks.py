from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.context import ctx
from app.models import BlockDomainInput, BlockRetryInput
from app.security import require_user

router = APIRouter(prefix="/api/blocks", tags=["blocks"], dependencies=[Depends(require_user)])


@router.get("")
async def list_blocks() -> dict:
    return {"backend": "hosts", "blocks": ctx.blocks.store.list()}


@router.post("/validate")
async def validate_domain(body: BlockDomainInput) -> dict:
    try:
        return await ctx.blocks.validate(body.domain)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("")
async def add_block(body: BlockDomainInput, user: str = Depends(require_user)) -> dict:
    if body.lock_mode == "password" and not ctx.proxy.has_unlock_password():
        raise HTTPException(
            status_code=400,
            detail="Set the password-lock unlock password in Settings before adding a password lock",
        )
    try:
        return await ctx.blocks.add(body.domain, body.host_ids, user, lock_mode=body.lock_mode)
    except ValueError as exc:
        status = 409 if "already" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/retry-all")
async def retry_all_blocks() -> dict:
    try:
        return await ctx.blocks.retry_all_failed()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{block_id}/retry")
async def retry_block(block_id: str, body: BlockRetryInput) -> dict:
    try:
        return await ctx.blocks.retry(block_id, body.host_ids)
    except ValueError as exc:
        status = 404 if "not found" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.delete("/{block_id}")
async def remove_block(block_id: str) -> dict:
    try:
        return await ctx.blocks.remove(block_id)
    except ValueError as exc:
        status = 404 if "not found" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
