from __future__ import annotations

import asyncio

from fastapi import WebSocket


class ConnectionManager:
    """Tracks dashboard WebSocket clients and fans out events."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def broadcast(self, message: dict) -> None:
        for websocket in list(self._connections):
            try:
                await websocket.send_json(message)
            except Exception:
                self.disconnect(websocket)

    async def broadcast_run(self, run_id: str, message: dict) -> None:
        await self.broadcast({**message, "run_id": run_id})

    async def broadcast_host(self, message: dict) -> None:
        await self.broadcast(message)
