from __future__ import annotations

import asyncio


async def _open_connection(host: str, port: int):
    return await asyncio.open_connection(host, port)


class HealthMonitor:
    """Lightweight SSH reachability probe for each enabled host.

    A bare TCP connect is not enough: a wedged or overloaded sshd accepts the
    connection but never sends its identification banner, so the host would
    show "online" while exec and screen view both fail. Require the SSH banner.
    """

    BANNER_PREFIX = b"SSH-"
    CONNECT_TIMEOUT = 3
    BANNER_TIMEOUT = 5

    def __init__(self, inventory, hub, default_interval: int = 15):
        self.inventory = inventory
        self.hub = hub
        self.default_interval = default_interval
        self._task: asyncio.Task | None = None
        self._statuses: dict[str, str] = {}
        self.on_online = None

    def _interval(self) -> int:
        try:
            return max(5, int(self.inventory.settings().get("health_interval_seconds", self.default_interval)))
        except Exception:
            return self.default_interval

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                await self.check_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(self._interval())

    async def check_once(self) -> None:
        hosts = [h for h in self.inventory.hosts() if h.get("enabled", True)]
        await asyncio.gather(*[self._probe(h) for h in hosts], return_exceptions=True)

    async def _probe(self, rec: dict) -> None:
        status = "offline"
        previous = self._statuses.get(rec["id"])
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                _open_connection(rec["host"], int(rec.get("port", 22))), timeout=self.CONNECT_TIMEOUT
            )
            banner = await asyncio.wait_for(reader.read(64), timeout=self.BANNER_TIMEOUT)
            if banner.startswith(self.BANNER_PREFIX):
                status = "online"
        except Exception:
            status = "offline"
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

        self._statuses[rec["id"]] = status
        await self.inventory.set_status(rec["id"], status, persist=False)
        try:
            await self.hub.broadcast_host({"type": "host:status", "host_id": rec["id"], "status": status})
        except Exception:
            pass
        if status == "online" and previous != "online":
            hook = self.on_online
            if hook is not None:
                try:
                    result = hook(rec["id"])
                    if asyncio.iscoroutine(result):
                        await result
                except Exception:
                    pass

    def get(self, host_id: str) -> str:
        return self._statuses.get(host_id, "unknown")
