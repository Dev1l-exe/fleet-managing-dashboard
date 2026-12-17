from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.api import (
    auth,
    blocks as blocks_routes,
    exec as exec_routes,
    hosts,
    inventory,
    onboarding,
    proxy as proxy_routes,
    runs,
    screen,
    settings as settings_routes,
)
from app.context import ctx

# Uvicorn configures only its own loggers, which leaves the application loggers
# at the root default (WARNING). Screen sessions are long-lived and mostly quiet,
# so make their lifecycle visible in the backend log.
_app_log = logging.getLogger("app")
if not _app_log.handlers:
    _app_handler = logging.StreamHandler()
    _app_handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s - %(message)s"))
    _app_log.addHandler(_app_handler)
_app_log.setLevel(logging.INFO)
_app_log.propagate = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    await ctx.blocks.resume()
    await ctx.proxy.start()
    await ctx.health.check_once()
    await ctx.blocks.auto_retry_startup()
    await ctx.health.start()
    try:
        yield
    finally:
        await ctx.health.stop()
        await ctx.proxy.stop()


app = FastAPI(title="Fleet Dashboard", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    SessionMiddleware,
    secret_key=ctx.config.session_secret,
    session_cookie="fleet_session",
    same_site="lax",
    https_only=ctx.config.tls_enabled,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(hosts.router)
app.include_router(blocks_routes.router)
app.include_router(exec_routes.router)
app.include_router(settings_routes.router)
app.include_router(inventory.router)
app.include_router(runs.router)
app.include_router(onboarding.router)
app.include_router(screen.router)
app.include_router(proxy_routes.router)
app.include_router(proxy_routes.internal_router)


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True}


@app.get("/api/local/status")
async def local_status(request: Request) -> dict:
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}:
        raise HTTPException(status_code=403, detail="Local access only")

    hosts = [h for h in ctx.inventory.hosts() if h.get("enabled", True)]
    online = sum(
        1
        for h in hosts
        if (h.get("last_status") or "unknown") in {"online", "busy", "connecting"}
    )
    return {"online": online, "offline": len(hosts) - online, "total": len(hosts)}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    user = None
    try:
        user = websocket.session.get("user")
    except Exception:
        user = None
    if not user:
        await websocket.accept()
        await websocket.close(code=4401)
        return

    await ctx.hub.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        ctx.hub.disconnect(websocket)


@app.websocket("/ws/screen/{host_id}")
async def screen_websocket_endpoint(websocket: WebSocket, host_id: str) -> None:
    await screen.screen_websocket(websocket, host_id)


# Serve the built frontend last so /api and /ws take precedence.
_dist = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=str(_dist), html=True), name="static")
