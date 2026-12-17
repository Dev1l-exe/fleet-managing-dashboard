import asyncio

import pytest

from app.models import ExecRequest
from app.services.executor import ExecutionManager
from app.services.ssh import SSHError


def make_host(host_id):
    return {
        "id": host_id,
        "display_name": f"Host {host_id}",
        "host": f"10.0.0.{host_id}",
        "port": 22,
        "username": "admin",
        "auth": {"type": "password"},
        "shell": "powershell",
        "enabled": True,
    }


class FakeSSH:
    def __init__(self, fail_times=0, kind="unreachable", exit_code=0, delay=0.01):
        self.fail_times = fail_times
        self.kind = kind
        self.exit_code = exit_code
        self.delay = delay
        self.calls = 0

    async def exec_script(self, rec, script, shell, flags, timeout, on_stdout=None, on_stderr=None):
        index = self.calls
        self.calls += 1
        if on_stdout:
            await on_stdout(f"running on {rec['id']}\n")
        await asyncio.sleep(self.delay)
        if index < self.fail_times:
            raise SSHError("simulated failure", self.kind)
        return {"exit_code": self.exit_code, "duration_ms": 10}


class FakeInventory:
    def __init__(self, hosts, settings=None):
        self._hosts = {h["id"]: h for h in hosts}
        self._settings = settings or {
            "default_shell": "powershell",
            "default_concurrency": 4,
            "max_concurrency": 8,
            "default_timeout_seconds": 30,
            "exec_flags": "",
        }
        self.statuses = {}

    def get(self, host_id):
        return self._hosts.get(host_id)

    def hosts(self):
        return list(self._hosts.values())

    def settings(self):
        return dict(self._settings)

    async def set_status(self, host_id, status, persist=False):
        self.statuses[host_id] = status


class FakeHub:
    def __init__(self):
        self.events = []

    async def broadcast_run(self, run_id, message):
        self.events.append(message)

    async def broadcast_host(self, message):
        self.events.append(message)


class FakeRuns:
    def __init__(self):
        self.saved = {}

    def save(self, run):
        self.saved[run["id"]] = run

    def get(self, run_id):
        return self.saved.get(run_id)

    def list(self, limit=50):
        return list(self.saved.values())

    def clear(self, skip_ids=None):
        skip = skip_ids or set()
        removed = [run_id for run_id in self.saved if run_id not in skip]
        for run_id in removed:
            del self.saved[run_id]
        return len(removed)


def make_manager(hosts, ssh, settings=None):
    inventory = FakeInventory(hosts, settings)
    hub = FakeHub()
    runs = FakeRuns()
    manager = ExecutionManager(ssh, inventory, runs, hub, object())
    return manager, inventory, hub


async def drive(manager, run):
    await asyncio.gather(*manager._tasks[run["id"]], return_exceptions=True)
    return manager.get(run["id"])


async def test_parallel_success():
    hosts = [make_host("1"), make_host("2"), make_host("3")]
    manager, _, hub = make_manager(hosts, FakeSSH())
    req = ExecRequest(host_ids=["1", "2", "3"], script="echo hi")
    run = await manager.start(req)
    final = await drive(manager, run)
    assert final["status"] == "success"
    assert all(n["status"] == "success" for n in final["nodes"])
    assert any(e["type"] == "node:stdout" for e in hub.events)
    assert any(e["type"] == "run:complete" for e in hub.events)


async def test_failure_marks_partial():
    hosts = [make_host("1"), make_host("2")]
    ssh = FakeSSH(fail_times=1)
    manager, _, _ = make_manager(hosts, ssh)
    run = await manager.start(ExecRequest(host_ids=["1", "2"], script="x"))
    final = await drive(manager, run)
    statuses = sorted(n["status"] for n in final["nodes"])
    assert statuses == ["success", "unreachable"]
    assert final["status"] == "partial"


async def test_retry_eventually_succeeds():
    hosts = [make_host("1")]
    ssh = FakeSSH(fail_times=1)
    manager, _, _ = make_manager(hosts, ssh)
    run = await manager.start(ExecRequest(host_ids=["1"], script="x", retries=1))
    final = await drive(manager, run)
    assert final["nodes"][0]["status"] == "success"
    assert ssh.calls == 2


async def test_nonzero_exit_is_failed():
    hosts = [make_host("1")]
    manager, _, _ = make_manager(hosts, FakeSSH(exit_code=2))
    run = await manager.start(ExecRequest(host_ids=["1"], script="x"))
    final = await drive(manager, run)
    assert final["nodes"][0]["status"] == "failed"
    assert final["status"] == "failed"


async def test_sequential_runs_in_order():
    hosts = [make_host("1"), make_host("2")]
    ssh = FakeSSH()
    manager, _, _ = make_manager(hosts, ssh)
    run = await manager.start(ExecRequest(host_ids=["1", "2"], script="x", mode="sequential"))
    final = await drive(manager, run)
    assert final["status"] == "success"


async def test_cancel_marks_canceled():
    hosts = [make_host("1")]
    ssh = FakeSSH(delay=5)
    manager, _, _ = make_manager(hosts, ssh)
    run = await manager.start(ExecRequest(host_ids=["1"], script="x"))
    await asyncio.sleep(0.05)
    canceled = await manager.cancel(run["id"])
    assert canceled["status"] == "canceled"


async def test_clear_history_removes_finished_runs():
    manager, _, _ = make_manager([make_host("1")], FakeSSH())
    run = await manager.start(ExecRequest(host_ids=["1"], script="x"))
    await drive(manager, run)

    assert await manager.clear_history() == 1
    assert manager.get(run["id"]) is None
    assert manager.list() == []


async def test_clear_history_keeps_active_runs():
    manager, _, _ = make_manager([make_host("1")], FakeSSH(delay=5))
    run = await manager.start(ExecRequest(host_ids=["1"], script="x"))
    await asyncio.sleep(0.05)

    assert await manager.clear_history() == 0
    assert manager.get(run["id"]) is not None

    await manager.cancel(run["id"])


async def test_no_valid_hosts_raises():
    manager, _, _ = make_manager([], FakeSSH())
    with pytest.raises(ValueError):
        await manager.start(ExecRequest(host_ids=["missing"], script="x"))
