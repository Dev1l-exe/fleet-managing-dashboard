"""Health monitor must require a real SSH banner, not just an open socket."""

from __future__ import annotations

import asyncio

import pytest

from app.services import health as health_mod
from app.services.health import HealthMonitor


class FakeReader:
    def __init__(self, data: bytes | Exception) -> None:
        self.data = data

    async def read(self, _size: int) -> bytes:
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class FakeWriter:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


class FakeInventory:
    def __init__(self) -> None:
        self.statuses: dict[str, str] = {}

    def hosts(self):
        return [{"id": "h1", "host": "192.0.2.10", "port": 22, "enabled": True}]

    def settings(self):
        return {"health_interval_seconds": 15}

    async def set_status(self, host_id: str, status: str, persist: bool = True) -> None:
        self.statuses[host_id] = status


class FakeHub:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def broadcast_host(self, message: dict) -> None:
        self.messages.append(message)


def _monitor() -> tuple[HealthMonitor, FakeInventory]:
    inventory = FakeInventory()
    return HealthMonitor(inventory, FakeHub()), inventory


def _use_connection(monkeypatch, reader: FakeReader | Exception, writer: FakeWriter | None = None):
    async def fake_open(host: str, port: int):
        if isinstance(reader, Exception):
            raise reader
        return reader, writer or FakeWriter()

    monkeypatch.setattr(health_mod, "_open_connection", fake_open)


def test_ssh_banner_marks_host_online(monkeypatch):
    monitor, inventory = _monitor()
    _use_connection(monkeypatch, FakeReader(b"SSH-2.0-OpenSSH_for_Windows_9.5\r\n"))

    asyncio.run(monitor._probe(inventory.hosts()[0]))

    assert inventory.statuses["h1"] == "online"
    assert monitor.get("h1") == "online"


def test_silent_socket_marks_host_offline(monkeypatch):
    """A wedged sshd accepts TCP but sends no banner."""
    monitor, inventory = _monitor()
    _use_connection(monkeypatch, FakeReader(b""))

    asyncio.run(monitor._probe(inventory.hosts()[0]))

    assert inventory.statuses["h1"] == "offline"
    assert monitor.get("h1") == "offline"


def test_non_ssh_banner_marks_host_offline(monkeypatch):
    monitor, inventory = _monitor()
    _use_connection(monkeypatch, FakeReader(b"HTTP/1.1 200 OK\r\n"))

    asyncio.run(monitor._probe(inventory.hosts()[0]))

    assert inventory.statuses["h1"] == "offline"


def test_connect_failure_marks_host_offline(monkeypatch):
    monitor, inventory = _monitor()
    _use_connection(monkeypatch, ConnectionRefusedError())

    asyncio.run(monitor._probe(inventory.hosts()[0]))

    assert inventory.statuses["h1"] == "offline"


def test_online_transition_notifies_once(monkeypatch):
    monitor, inventory = _monitor()
    seen: list[str] = []

    async def hook(host_id: str) -> None:
        seen.append(host_id)

    monitor.on_online = hook
    _use_connection(monkeypatch, FakeReader(b"SSH-2.0-OpenSSH_for_Windows_9.5\r\n"))

    asyncio.run(monitor._probe(inventory.hosts()[0]))
    asyncio.run(monitor._probe(inventory.hosts()[0]))

    assert seen == ["h1"]


def test_banner_read_error_closes_writer_and_marks_offline(monkeypatch):
    monitor, inventory = _monitor()
    writer = FakeWriter()
    _use_connection(monkeypatch, FakeReader(OSError("reset")), writer)

    asyncio.run(monitor._probe(inventory.hosts()[0]))

    assert inventory.statuses["h1"] == "offline"
    assert writer.closed is True


def test_banner_timeout_marks_host_offline(monkeypatch):
    monitor, inventory = _monitor()
    monitor.BANNER_TIMEOUT = 0.05

    class HangingReader:
        async def read(self, _size: int) -> bytes:
            await asyncio.sleep(1)
            return b""

    async def fake_open(host: str, port: int):
        return HangingReader(), FakeWriter()

    monkeypatch.setattr(health_mod, "_open_connection", fake_open)

    asyncio.run(monitor._probe(inventory.hosts()[0]))

    assert inventory.statuses["h1"] == "offline"
