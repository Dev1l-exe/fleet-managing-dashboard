from __future__ import annotations

from fastapi import APIRouter, Depends

from app.context import ctx
from app.models import SettingsModel
from app.security import require_user

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_user)])


@router.get("")
async def get_settings() -> dict:
    return ctx.inventory.settings()


@router.put("")
async def update_settings(body: SettingsModel) -> dict:
    return await ctx.inventory.update_settings(body.model_dump())
