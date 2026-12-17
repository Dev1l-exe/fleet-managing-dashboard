"""Domain-block auto-retry and completion notification behavior."""

from __future__ import annotations

import asyncio
import copy

import pytest

from app.services.blocks import BlockService


def make_host(host_id: str, status: str = "online") -> dict:
    return {
        "id": host_id,
        "display_name": f"Station {host_id}",
        "host": f"10.0.0.{host_id}",
        "port": 22,
        "enabled": True,
        "last_status": status,
    }


def host_entry(name: str, status: str) -> dict:
    return {"host_name": name, "status": status, "error": None}


class FakeInventory:
    def __init__(self, hosts, settings=None):
        self._hosts = {host["id"]: host for host in hosts}
        self._settings = settings or {
            "blocks_auto_retry": True,
            "blocks_auto_retry_debounce_seconds": 20,
            "blocks_auto_retry_cooldown_seconds": 600,
        }

    def hosts(self):
        return list(self._hosts.values())

    def get(self, host_id):
        return self._hosts.get(host_id)

    def settings(self):
        return dict(self._settings)


class FakeHub:
    def __init__(self):
        self.events: list[dict] = []

    async def broadcast_host(self, message: dict):
        self.events.append(message)


class FakeExecutor:
    def __init__(self):
        self.hub = FakeHub()


class FakeStore:
    def __init__(self, blocks: list[dict]):
        self._blocks = copy.deepcopy(blocks)
        self.updates: list[tuple[str, dict]] = []

    def list(self):
        return copy.deepcopy(self._blocks)

    def get(self, block_id):
        for block in self._blocks:
            if block["id"] == block_id:
                return copy.deepcopy(block)
        return None

    async def add(self, record):
        self._blocks.append(copy.deepcopy(record))
        return copy.deepcopy(record)

    async def update(self, block_id, patch):
        for block in self._blocks:
            if block["id"] == block_id:
                block.update(patch)
                self.updates.append((block_id, patch))
                return copy.deepcopy(block)
        return None

    async def delete(self, block_id):
        remaining = [block for block in self._blocks if block["id"] != block_id]
        if len(remaining) == len(self._blocks):
            return False
        self._blocks = remaining
        return True


def _service(hosts, blocks, settings=None):
    executor = FakeExecutor()
    return BlockService(FakeInventory(hosts, settings), executor, FakeStore(blocks)), executor


def test_retry_targets_skip_success_and_handle_unblocks():
    block = {
        "action": "add",
        "hosts": {"a": host_entry("A", "success"), "b": host_entry("B", "timeout")},
    }
    assert BlockService._retry_targets(block) == ["b"]

    removing = {
        "action": "remove",
        "pending_host_ids": ["a", "b"],
        "hosts": {"a": host_entry("A", "success"), "b": host_entry("B", "unreachable")},
    }
    assert BlockService._retry_targets(removing) == ["b"]


def test_auto_retry_targets_online_failed_hosts_only(monkeypatch):
    hosts = [make_host("a"), make_host("b", "offline"), make_host("c")]
    blocks = [
        {
            "id": "blk",
            "domain": "poki.com",
            "action": "add",
            "state": "partial",
            "hosts": {
                "a": host_entry("A", "success"),
                "b": host_entry("B", "timeout"),
                "c": host_entry("C", "unreachable"),
            },
        }
    ]
    service, _ = _service(hosts, blocks)
    calls = []

    async def fake_retry(block_id, host_ids=None, reason="manual"):
        calls.append((block_id, list(host_ids), reason))
        return {"id": block_id}

    monkeypatch.setattr(service, "retry", fake_retry)

    asyncio.run(service._auto_retry_candidates({"a", "b", "c"}, cooldown=600))

    assert calls == [("blk", ["c"], "auto")]


def test_auto_retry_honors_per_host_cooldown(monkeypatch):
    hosts = [make_host("a")]
    blocks = [
        {
            "id": "blk",
            "domain": "poki.com",
            "action": "add",
            "state": "partial",
            "hosts": {"a": host_entry("A", "timeout")},
        }
    ]
    service, _ = _service(hosts, blocks)
    calls = []

    async def fake_retry(block_id, host_ids=None, reason="manual"):
        calls.append((block_id, list(host_ids), reason))
        return {"id": block_id}

    monkeypatch.setattr(service, "retry", fake_retry)

    asyncio.run(service._auto_retry_candidates({"a"}, cooldown=600))
    asyncio.run(service._auto_retry_candidates({"a"}, cooldown=600))

    assert calls == [("blk", ["a"], "auto")]


def test_auto_retry_skips_disabled_and_in_flight(monkeypatch):
    hosts = [make_host("a")]
    blocks = [
        {
            "id": "blk",
            "domain": "poki.com",
            "action": "add",
            "state": "applying",
            "hosts": {"a": host_entry("A", "timeout")},
        }
    ]
    service, _ = _service(hosts, blocks, {"blocks_auto_retry": False})
    called = []

    async def fake_retry(block_id, host_ids=None, reason="manual"):
        called.append(block_id)

    monkeypatch.setattr(service, "retry", fake_retry)
    service.note_host_online("a")
    assert service._auto_task is None
    asyncio.run(service._auto_retry_candidates({"a"}, cooldown=600))
    assert called == []


def test_completion_event_reports_counts_and_reason():
    hosts = [make_host("a"), make_host("b", "offline")]
    block = {
        "id": "blk",
        "domain": "poki.com",
        "action": "add",
        "hosts": {
            "a": host_entry("A", "success"),
            "b": host_entry("B", "unreachable"),
        },
    }
    service, executor = _service(hosts, [block])
    service._run_reason["run1"] = "auto"

    asyncio.run(service._broadcast_complete(block, "run1", "partial"))

    event = executor.hub.events[-1]
    assert event["type"] == "block:complete"
    assert event["reason"] == "auto"
    assert event["block"] == {
        "id": "blk",
        "domain": "poki.com",
        "action": "add",
        "state": "partial",
        "lock_mode": "full",
    }
    assert event["summary"] == {
        "total": 2,
        "success": 1,
        "failed": 1,
        "offline": 1,
        "failed_hosts": ["B"],
    }


def test_password_lock_add_skips_hosts_rollout(monkeypatch):
    service, executor = _service([make_host("a")], [])

    async def fake_validate(raw):
        return {
            "domain": "poki.com",
            "names": ["poki.com", "www.poki.com"],
            "resolved": ["203.0.113.10"],
        }

    monkeypatch.setattr(service, "validate", fake_validate)

    block = asyncio.run(service.add("poki.com", None, "admin", lock_mode="password"))

    assert block["lock_mode"] == "password"
    assert block["state"] == "active"
    assert block["hosts"] == {}
    assert block["last_run_id"] is None
    assert executor.hub.events[-1] == {"type": "blocks:updated"}
    assert service.store.list()[0]["domain"] == "poki.com"


def test_password_lock_remove_deletes_without_rollout():
    blocks = [
        {
            "id": "blk",
            "domain": "poki.com",
            "names": ["poki.com", "www.poki.com"],
            "action": "add",
            "lock_mode": "password",
            "state": "active",
            "hosts": {},
        }
    ]
    service, executor = _service([make_host("a")], blocks)

    result = asyncio.run(service.remove("blk"))

    assert result == {"id": "blk", "domain": "poki.com", "deleted": True}
    assert service.store.list() == []
    assert executor.hub.events[-1] == {"type": "blocks:updated"}


def test_password_lock_retry_is_rejected():
    blocks = [
        {
            "id": "blk",
            "domain": "poki.com",
            "action": "add",
            "lock_mode": "password",
            "state": "active",
            "hosts": {},
        }
    ]
    service, _ = _service([make_host("a")], blocks)

    with pytest.raises(ValueError, match="no host rollouts"):
        asyncio.run(service.retry("blk"))


def test_auto_retry_skips_password_blocks(monkeypatch):
    hosts = [make_host("a")]
    blocks = [
        {
            "id": "blk",
            "domain": "poki.com",
            "action": "add",
            "lock_mode": "password",
            "state": "active",
            "hosts": {"a": host_entry("A", "timeout")},
        }
    ]
    service, _ = _service(hosts, blocks)
    calls = []

    async def fake_retry(block_id, host_ids=None, reason="manual"):
        calls.append((block_id, list(host_ids), reason))
        return {"id": block_id}

    monkeypatch.setattr(service, "retry", fake_retry)

    asyncio.run(service._auto_retry_candidates({"a"}, cooldown=600))

    assert calls == []


def test_retry_all_skips_password_blocks(monkeypatch):
    hosts = [make_host("a")]
    blocks = [
        {
            "id": "blk",
            "domain": "poki.com",
            "action": "add",
            "lock_mode": "password",
            "state": "active",
            "hosts": {"a": host_entry("A", "timeout")},
        }
    ]
    service, _ = _service(hosts, blocks)
    calls = []

    async def fake_launch(block, host_ids, reason="manual"):
        calls.append((block["id"], list(host_ids)))
        return block

    monkeypatch.setattr(service, "_launch", fake_launch)

    result = asyncio.run(service.retry_all_failed())

    assert calls == []
    assert result["launched"] == []
