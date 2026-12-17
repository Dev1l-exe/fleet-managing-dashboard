from __future__ import annotations

import asyncio
import uuid

from app.models import ExecRequest
from app.services.ssh import SSHError
from app.store.inventory import now_iso


class ExecutionManager:
    """Runs scripts across hosts with bounded concurrency, timeouts and retries."""

    def __init__(self, ssh, inventory, runs_store, hub, config):
        self.ssh = ssh
        self.inventory = inventory
        self.runs_store = runs_store
        self.hub = hub
        self.config = config
        self._runs: dict[str, dict] = {}
        self._tasks: dict[str, list[asyncio.Task]] = {}
        self._canceled: set[str] = set()
        self._host_locks: dict[str, asyncio.Lock] = {}

    def get(self, run_id: str) -> dict | None:
        return self._runs.get(run_id) or self.runs_store.get(run_id)

    def list(self, limit: int = 50) -> list[dict]:
        merged: dict[str, dict] = {r["id"]: r for r in self.runs_store.list(limit)}
        for run_id, run in self._runs.items():
            merged[run_id] = run
        runs = sorted(merged.values(), key=lambda r: r.get("created_at", ""), reverse=True)
        return runs[:limit]

    async def start(self, request: ExecRequest) -> dict:
        settings = self.inventory.settings()
        shell = request.shell if request.shell != "inherit" else settings.get("default_shell", "powershell")
        concurrency = request.concurrency or settings.get("default_concurrency", 8)
        concurrency = max(1, min(int(concurrency), int(settings.get("max_concurrency", 32))))
        timeout = request.timeout_seconds or settings.get("default_timeout_seconds", 120)

        hosts = []
        for host_id in request.host_ids:
            rec = self.inventory.get(host_id)
            if rec:
                hosts.append(rec)
        if not hosts:
            raise ValueError("No valid hosts selected")

        run = {
            "id": uuid.uuid4().hex,
            "created_at": now_iso(),
            "script": request.script,
            "shell": shell,
            "mode": request.mode,
            "concurrency": concurrency,
            "timeout_seconds": int(timeout),
            "retries": max(0, int(request.retries)),
            "serialize_hosts": bool(request.serialize_hosts),
            "host_ids": [h["id"] for h in hosts],
            "status": "running",
            "nodes": [
                {
                    "host_id": h["id"],
                    "host_name": h.get("display_name") or h.get("host"),
                    "status": "pending",
                    "exit_code": None,
                    "duration_ms": None,
                    "error": None,
                    "started_at": None,
                    "ended_at": None,
                }
                for h in hosts
            ],
            "finished_at": None,
        }
        self._runs[run["id"]] = run
        self.runs_store.save(run)
        task = asyncio.create_task(self._execute(run, hosts, request, settings))
        self._tasks[run["id"]] = [task]
        return run

    async def _execute(self, run: dict, hosts: list[dict], request: ExecRequest, settings: dict) -> None:
        limit = 1 if run["mode"] == "sequential" else run["concurrency"]
        semaphore = asyncio.Semaphore(max(1, limit))
        nodes = {n["host_id"]: n for n in run["nodes"]}

        async def worker(rec: dict) -> None:
            async with semaphore:
                if not run["serialize_hosts"]:
                    await self._run_node(run, nodes[rec["id"]], rec, settings)
                    return
                lock = self._host_locks.setdefault(rec["id"], asyncio.Lock())
                async with lock:
                    await self._run_node(run, nodes[rec["id"]], rec, settings)

        tasks = [asyncio.create_task(worker(rec)) for rec in hosts]
        self._tasks[run["id"]] = tasks
        await asyncio.gather(*tasks, return_exceptions=True)

        if run["id"] in self._canceled or run["status"] == "canceled":
            run["status"] = "canceled"
        else:
            statuses = [n["status"] for n in run["nodes"]]
            if all(s == "success" for s in statuses):
                run["status"] = "success"
            elif all(s != "success" for s in statuses):
                run["status"] = "failed"
            else:
                run["status"] = "partial"
        run["finished_at"] = now_iso()
        self.runs_store.save(run)
        await self.hub.broadcast_run(run["id"], {"type": "run:complete", "run": run})

    async def _run_node(self, run: dict, node: dict, rec: dict, settings: dict) -> None:
        host_id = rec["id"]
        run_id = run["id"]
        node["status"] = "connecting"
        node["started_at"] = now_iso()
        await self.inventory.set_status(host_id, "connecting")
        await self.hub.broadcast_run(run_id, {"type": "node:status", "host_id": host_id, "node": node})

        attempt = 0
        while True:
            try:
                await self.inventory.set_status(host_id, "busy")
                node["status"] = "running"
                await self.hub.broadcast_run(run_id, {"type": "node:status", "host_id": host_id, "node": node})

                async def on_stdout(data: str) -> None:
                    await self.hub.broadcast_run(run_id, {"type": "node:stdout", "host_id": host_id, "data": data})

                async def on_stderr(data: str) -> None:
                    await self.hub.broadcast_run(run_id, {"type": "node:stderr", "host_id": host_id, "data": data})

                result = await self.ssh.exec_script(
                    rec,
                    run["script"],
                    run["shell"],
                    settings.get("exec_flags", ""),
                    run["timeout_seconds"],
                    on_stdout,
                    on_stderr,
                )
                node["exit_code"] = result["exit_code"]
                node["duration_ms"] = result["duration_ms"]
                node["status"] = "success" if result["exit_code"] == 0 else "failed"
                node["ended_at"] = now_iso()
                await self.inventory.set_status(host_id, "online", persist=True)
                break
            except asyncio.CancelledError:
                node["status"] = "canceled"
                node["ended_at"] = now_iso()
                raise
            except SSHError as exc:
                if exc.kind in ("unreachable", "timeout") and attempt < run["retries"]:
                    attempt += 1
                    await asyncio.sleep(min(2 ** attempt, 10))
                    continue
                node["status"] = {
                    "timeout": "timeout",
                    "unreachable": "unreachable",
                    "auth": "failed",
                    "hostkey": "failed",
                }.get(exc.kind, "failed")
                node["error"] = str(exc)
                node["ended_at"] = now_iso()
                await self.inventory.set_status(
                    host_id, "offline" if exc.kind == "unreachable" else "error", persist=True
                )
                break
            except Exception as exc:  # noqa: BLE001
                node["status"] = "failed"
                node["error"] = repr(exc)
                node["ended_at"] = now_iso()
                break

        self.runs_store.save(run)
        await self.hub.broadcast_run(run_id, {"type": "node:exit", "host_id": host_id, "node": node})

    async def clear_history(self) -> int:
        active_ids = {run_id for run_id, run in self._runs.items() if run.get("status") == "running"}
        active_ids |= {
            run_id for run_id, tasks in self._tasks.items() if any(not task.done() for task in tasks)
        }

        deleted = self.runs_store.clear(skip_ids=active_ids)
        for run_id in list(self._runs):
            if run_id not in active_ids:
                self._runs.pop(run_id, None)
                self._tasks.pop(run_id, None)
                self._canceled.discard(run_id)
        return deleted

    async def cancel(self, run_id: str) -> dict | None:
        self._canceled.add(run_id)
        for task in self._tasks.get(run_id, []):
            task.cancel()
        run = self._runs.get(run_id)
        if run is None:
            return None
        for node in run["nodes"]:
            if node["status"] in ("pending", "connecting", "running"):
                node["status"] = "canceled"
                node["ended_at"] = now_iso()
        run["status"] = "canceled"
        run["finished_at"] = now_iso()
        self.runs_store.save(run)
        await self.hub.broadcast_run(run_id, {"type": "run:complete", "run": run})
        return run
