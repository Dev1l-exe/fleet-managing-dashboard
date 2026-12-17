from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request

from app.context import ctx
from app.models import LoginInput
from app.security import require_user, verify_admin_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

_WINDOW_SECONDS = 60
_MAX_ATTEMPTS = 8
_attempts: defaultdict[str, deque] = defaultdict(deque)


def _rate_ok(ip: str) -> bool:
    now = time.time()
    queue = _attempts[ip]
    while queue and now - queue[0] > _WINDOW_SECONDS:
        queue.popleft()
    return len(queue) < _MAX_ATTEMPTS


@router.post("/login")
async def login(body: LoginInput, request: Request):
    ip = request.client.host if request.client else "unknown"
    if not _rate_ok(ip):
        raise HTTPException(status_code=429, detail="Too many attempts, try again shortly")
    if body.username != ctx.config.admin_username or not verify_admin_password(body.password):
        _attempts[ip].append(time.time())
        raise HTTPException(status_code=401, detail="Invalid username or password")
    request.session["user"] = body.username
    return {"user": body.username}


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@router.get("/me")
async def me(user: str = Depends(require_user)):
    return {"user": user}
