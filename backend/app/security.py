from __future__ import annotations

import hmac

from fastapi import HTTPException, Request

from app.context import ctx


def require_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def hash_secret(password: str) -> str:
    from argon2 import PasswordHasher

    return PasswordHasher().hash(password)


def verify_secret(encoded: str, password: str) -> bool:
    if not encoded:
        return False
    from argon2 import PasswordHasher
    from argon2.exceptions import VerificationError

    try:
        return PasswordHasher().verify(encoded, password)
    except (VerificationError, Exception):
        return False


def verify_admin_password(password: str) -> bool:
    cfg = ctx.config
    if cfg.admin_password_hash:
        return verify_secret(cfg.admin_password_hash, password)
    return hmac.compare_digest(password, cfg.admin_password)


def require_proxy_token(request: Request) -> None:
    expected = getattr(getattr(ctx, "proxy", None), "api_token", "") or ""
    supplied = request.headers.get("x-fleet-proxy-token", "")
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=403, detail="Invalid proxy token")
