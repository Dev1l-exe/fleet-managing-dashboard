from __future__ import annotations

import asyncio
import re
import socket
import time
import uuid
from typing import Optional

from app.models import ExecRequest
from app.store.blocks import BlockStore
from app.store.inventory import now_iso

DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)
ACTIVE_STATES = {"applying", "active", "partial", "removing", "remove_partial"}


class BlockService:
    """Validates domains and pushes hosts-file blocks through the exec manager."""

    def __init__(self, inventory, executor, store: BlockStore):
        self.inventory = inventory
        self.executor = executor
        self.store = store
        self._watchers: dict[str, asyncio.Task] = {}
        self._operation_lock = asyncio.Lock()
        self._auto_task: asyncio.Task | None = None
        self._auto_candidates: set[str] = set()
        self._auto_last: dict[tuple[str, str], float] = {}
        self._run_reason: dict[str, str] = {}

    async def resume(self) -> None:
        """Reattach watchers for operations that were in flight at shutdown."""
        for block in self.store.list():
            if block.get("lock_mode") == "password":
                continue
            if block.get("state") in ("applying", "removing") and block.get("last_run_id"):
                self._watch(block["id"], block["last_run_id"])

    @staticmethod
    def _ps_literal(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    def normalize(self, raw: str) -> dict:
        if not isinstance(raw, str):
            raise ValueError("Domain must be text")
        value = raw.strip().lower().rstrip(".")
        if not value:
            raise ValueError("Enter a domain")
        if len(value) > 253:
            raise ValueError("Domain is too long")
        if "://" in value or any(ch in value for ch in " /\\:*?@#\t\r\n"):
            raise ValueError("Enter a domain name only (no URL, IP, wildcard or path)")
        try:
            value = value.encode("idna").decode("ascii")
        except (UnicodeError, UnicodeDecodeError):
            raise ValueError("Domain contains characters that cannot be encoded") from None
        if value.startswith("www."):
            value = value[4:]
        if not DOMAIN_RE.match(value):
            raise ValueError("That does not look like a valid domain (example: poki.com)")
        names = [value]
        www = f"www.{value}"
        if www not in names:
            names.append(www)
        return {"domain": value, "names": names}

    async def validate(self, raw: str) -> dict:
        normalized = self.normalize(raw)
        loop = asyncio.get_running_loop()
        try:
            infos = await asyncio.wait_for(
                loop.getaddrinfo(normalized["domain"], None, type=socket.SOCK_STREAM),
                timeout=5,
            )
        except (OSError, socket.gaierror, asyncio.TimeoutError):
            raise ValueError("Domain does not resolve; check the spelling") from None
        addresses = sorted({info[4][0] for info in infos if info and info[4]})
        if not addresses:
            raise ValueError("Domain does not resolve; check the spelling")
        return {**normalized, "resolved": addresses[:10]}

    @staticmethod
    def build_script(names: list[str], *, remove: bool) -> str:
        literal_names = ", ".join(BlockService._ps_literal(name) for name in names)
        domain = names[0]
        action = "remove" if remove else "add"
        return f"""$ErrorActionPreference = 'Stop'
$domain = {BlockService._ps_literal(domain)}
$names = @({literal_names})
$remove = ${'true' if remove else 'false'}
$startMarker = "# fleet-block-start:$domain"
$endMarker = "# fleet-block-end:$domain"

$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($id)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {{
  throw 'Administrator rights are required to edit the hosts file'
}}

$path = Join-Path $env:WINDIR 'System32\\drivers\\etc\\hosts'
if (-not (Test-Path -LiteralPath $path)) {{ throw "Hosts file not found: $path" }}
$mutex = New-Object System.Threading.Mutex($false, 'FleetHostsEditor')
if (-not $mutex.WaitOne(120000)) {{ throw 'Timed out waiting for the hosts-file lock' }}
try {{
  $original = Get-Content -LiteralPath $path -Raw
  $lines = $original -split '\\r?\\n'

  $filtered = New-Object System.Collections.Generic.List[string]
  $skipping = $false
  foreach ($line in $lines) {{
    $trimmed = $line.Trim()
    if ($trimmed -eq $startMarker) {{ $skipping = $true; continue }}
    if ($trimmed -eq $endMarker) {{ $skipping = $false; continue }}
    if (-not $skipping) {{ $filtered.Add($line) | Out-Null }}
  }}
  while ($filtered.Count -gt 0 -and [string]::IsNullOrWhiteSpace($filtered[$filtered.Count - 1])) {{
    $filtered.RemoveAt($filtered.Count - 1)
  }}

  if (-not $remove) {{
    if ($filtered.Count -gt 0 -and -not [string]::IsNullOrWhiteSpace($filtered[$filtered.Count - 1])) {{
      $filtered.Add('') | Out-Null
    }}
    $filtered.Add($startMarker)
    foreach ($name in $names) {{ $filtered.Add("0.0.0.0 $name") | Out-Null }}
    $filtered.Add($endMarker)
  }}

  $newText = [string]::Join("`r`n", $filtered) + "`r`n"
  $backup = Join-Path (Split-Path $path -Parent) 'hosts.fleet-backup'
  if (-not (Test-Path -LiteralPath $backup)) {{
    Copy-Item -LiteralPath $path -Destination $backup -Force
  }}
  $tmp = "$path.fleet-$([guid]::NewGuid().ToString('N')).tmp"
  [IO.File]::WriteAllText($tmp, $newText, (New-Object System.Text.UTF8Encoding -ArgumentList $false))
  Move-Item -LiteralPath $tmp -Destination $path -Force
}} finally {{
  $mutex.ReleaseMutex()
  $mutex.Dispose()
}}
ipconfig /flushdns | Out-Null
Write-Output "fleet-block $domain $action ok"
"""

    def _target_hosts(self, host_ids: Optional[list[str]] = None) -> list[dict]:
        hosts = [h for h in self.inventory.hosts() if h.get("enabled", True)]
        if host_ids is None:
            return hosts
        wanted = set(host_ids)
        return [h for h in hosts if h.get("id") in wanted]

    def _host_map(self, nodes: list[dict], previous: Optional[dict] = None) -> dict:
        result = dict(previous or {})
        for node in nodes:
            host_id = node.get("host_id")
            if not host_id:
                continue
            result[host_id] = {
                "host_name": node.get("host_name") or host_id,
                "status": node.get("status", "pending"),
                "error": node.get("error"),
            }
        return result

    def _auto_config(self) -> tuple[bool, int, int]:
        settings = self.inventory.settings()
        enabled = bool(settings.get("blocks_auto_retry", True))
        try:
            debounce = max(5, int(settings.get("blocks_auto_retry_debounce_seconds", 20)))
        except (TypeError, ValueError):
            debounce = 20
        try:
            cooldown = max(60, int(settings.get("blocks_auto_retry_cooldown_seconds", 600)))
        except (TypeError, ValueError):
            cooldown = 600
        return enabled, debounce, cooldown

    @staticmethod
    def _retry_targets(block: dict) -> list[str]:
        hosts = block.get("hosts", {})
        if block.get("action") == "remove":
            source = block.get("pending_host_ids") or [
                host_id for host_id, entry in hosts.items() if entry.get("status") == "success"
            ]
        else:
            source = list(hosts)
        return [host_id for host_id in source if hosts.get(host_id, {}).get("status") != "success"]

    def note_host_online(self, host_id: str) -> None:
        """Called by the health monitor when a station comes back online."""
        if not self._auto_config()[0]:
            return
        self._auto_candidates.add(host_id)
        if self._auto_task is None or self._auto_task.done():
            self._auto_task = asyncio.create_task(self._auto_worker())

    async def auto_retry_startup(self) -> None:
        """Retry pending hosts that are already online when the backend starts."""
        if not self._auto_config()[0]:
            return
        online = {host["id"] for host in self._target_hosts() if host.get("last_status") == "online"}
        if not online:
            return
        self._auto_candidates.update(online)
        if self._auto_task is None or self._auto_task.done():
            self._auto_task = asyncio.create_task(self._auto_worker())

    def _cooled_down(self, block_id: str, host_id: str, cooldown: int) -> bool:
        last = self._auto_last.get((block_id, host_id))
        return last is None or (time.monotonic() - last) >= cooldown

    async def _auto_worker(self) -> None:
        try:
            _, debounce, cooldown = self._auto_config()
            await asyncio.sleep(debounce)
            candidates = set(self._auto_candidates)
            self._auto_candidates.clear()
            if candidates:
                await self._auto_retry_candidates(candidates, cooldown)
        finally:
            self._auto_task = None
            if self._auto_candidates and self._auto_config()[0]:
                self._auto_task = asyncio.create_task(self._auto_worker())

    async def _auto_retry_candidates(self, candidates: set[str], cooldown: int) -> None:
        online = {host["id"] for host in self._target_hosts() if host.get("last_status") == "online"}
        wanted = candidates & online
        if not wanted:
            return
        for block in self.store.list():
            if block.get("lock_mode") == "password":
                continue
            if block.get("state") not in ("active", "partial", "remove_partial"):
                continue
            targets = [
                host_id
                for host_id in self._retry_targets(block)
                if host_id in wanted and self._cooled_down(block["id"], host_id, cooldown)
            ]
            if not targets:
                continue
            try:
                await self.retry(block["id"], targets, reason="auto")
            except ValueError:
                continue
            now = time.monotonic()
            for host_id in targets:
                self._auto_last[(block["id"], host_id)] = now
            await self.store.update(
                block["id"],
                {
                    "last_auto_retry_at": now_iso(),
                    "auto_retry_count": int(block.get("auto_retry_count") or 0) + 1,
                },
            )
            await asyncio.sleep(1.5)

    async def _launch(self, block: dict, host_ids: list[str], reason: str = "manual") -> dict:
        if block.get("lock_mode") == "password":
            raise ValueError("Password-locked domains have no host rollouts")
        script = self.build_script(block["names"], remove=block["action"] == "remove")
        request = ExecRequest(
            host_ids=host_ids,
            script=script,
            shell="powershell",
            mode="parallel",
            retries=1,
            serialize_hosts=True,
        )
        run = await self.executor.start(request)
        self._run_reason[run["id"]] = reason
        hosts = self._host_map(run["nodes"], block.get("hosts"))
        patch = {"last_run_id": run["id"], "hosts": hosts, "pending_host_ids": list(host_ids)}
        if block["action"] == "remove":
            patch["state"] = "removing"
        else:
            patch["state"] = "applying"
        updated = await self.store.update(block["id"], patch)
        return updated or block

    def _watch(self, block_id: str, run_id: str) -> None:
        previous = self._watchers.get(block_id)
        if previous is not None and not previous.done():
            previous.cancel()
        task = asyncio.create_task(self._watch_operation(block_id, run_id))
        self._watchers[block_id] = task

    async def _watch_operation(self, block_id: str, run_id: str) -> None:
        for _ in range(900):  # up to 15 minutes
            await asyncio.sleep(0.6)
            block = self.store.get(block_id)
            if block is None:
                return
            run = self.executor.get(run_id)
            if run is None:
                continue
            await self.store.sync_hosts(block_id, run.get("nodes", []))
            if run.get("status") == "running":
                continue
            current = self.store.get(block_id)
            if current is None:
                return
            if current.get("action") == "remove":
                pending = current.get("pending_host_ids") or list(current.get("hosts", {}))
            else:
                enabled_ids = {host.get("id") for host in self._target_hosts()}
                pending = [
                    host_id
                    for host_id in current.get("hosts", {})
                    if host_id in enabled_ids
                ] or list(current.get("hosts", {}))
            statuses = [
                current.get("hosts", {}).get(host_id, {}).get("status") for host_id in pending
            ]
            all_success = bool(statuses) and all(status == "success" for status in statuses)
            if current.get("action") == "remove":
                if all_success:
                    await self.store.delete(block_id)
                    state = "removed"
                else:
                    await self.store.update(block_id, {"state": "remove_partial"})
                    state = "remove_partial"
            else:
                state = "active" if all_success else "partial"
                await self.store.update(block_id, {"state": state})
            try:
                await self.executor.hub.broadcast_host({"type": "blocks:updated"})
            except Exception:
                pass
            await self._broadcast_complete(current, run_id, state)
            self._watchers.pop(block_id, None)
            return

    async def _broadcast_complete(self, block: dict, run_id: str, state: str) -> None:
        hosts = block.get("hosts", {})
        scope = [host_id for host_id in (block.get("pending_host_ids") or []) if host_id in hosts]
        if not scope:
            scope = list(hosts)
        failed = [
            (host_id, hosts.get(host_id, {}))
            for host_id in scope
            if hosts.get(host_id, {}).get("status") != "success"
        ]
        online = {host["id"] for host in self._target_hosts() if host.get("last_status") == "online"}
        summary = {
            "total": len(scope),
            "success": len(scope) - len(failed),
            "failed": len(failed),
            "offline": sum(1 for host_id, _ in failed if host_id not in online),
            "failed_hosts": [entry.get("host_name") or host_id for host_id, entry in failed[:8]],
        }
        event = {
            "type": "block:complete",
            "run_id": run_id,
            "reason": self._run_reason.pop(run_id, "manual"),
            "block": {
                "id": block.get("id"),
                "domain": block.get("domain"),
                "action": block.get("action"),
                "state": state,
                "lock_mode": block.get("lock_mode", "full"),
            },
            "summary": summary,
        }
        try:
            await self.executor.hub.broadcast_host(event)
        except Exception:
            pass

    async def _broadcast_updated(self) -> None:
        try:
            await self.executor.hub.broadcast_host({"type": "blocks:updated"})
        except Exception:
            pass

    async def add(
        self,
        raw: str,
        host_ids: Optional[list[str]],
        user: str,
        lock_mode: str = "full",
    ) -> dict:
        if lock_mode not in ("full", "password"):
            raise ValueError("Unknown lock mode")
        async with self._operation_lock:
            normalized = await self.validate(raw)
            for existing in self.store.list():
                if existing.get("domain") == normalized["domain"] and existing.get("state") in ACTIVE_STATES:
                    raise ValueError(f"{normalized['domain']} is already in the fleet block list")

            if lock_mode == "password":
                record = {
                    "id": uuid.uuid4().hex,
                    "domain": normalized["domain"],
                    "names": normalized["names"],
                    "action": "add",
                    "lock_mode": "password",
                    "state": "active",
                    "created_at": now_iso(),
                    "updated_at": now_iso(),
                    "created_by": user,
                    "last_run_id": None,
                    "hosts": {},
                }
                block = await self.store.add(record)
                await self._broadcast_updated()
                return block

            hosts = self._target_hosts(host_ids)
            if not hosts:
                raise ValueError("No enabled hosts selected")
            record = {
                "id": uuid.uuid4().hex,
                "domain": normalized["domain"],
                "names": normalized["names"],
                "action": "add",
                "lock_mode": "full",
                "state": "applying",
                "created_at": now_iso(),
                "updated_at": now_iso(),
                "created_by": user,
                "last_run_id": None,
                "hosts": self._host_map(
                    [
                        {"host_id": h["id"], "host_name": h.get("display_name"), "status": "pending"}
                        for h in hosts
                    ]
                ),
            }
            block = await self.store.add(record)
            await self._broadcast_updated()
            updated = await self._launch(block, [h["id"] for h in hosts])
            self._watch(updated["id"], updated["last_run_id"])
            return updated

    async def retry(self, block_id: str, host_ids: Optional[list[str]] = None, reason: str = "manual") -> dict:
        async with self._operation_lock:
            block = self.store.get(block_id)
            if block is None:
                raise ValueError("Block not found")
            if block.get("lock_mode") == "password":
                raise ValueError("Password-locked domains have no host rollouts")
            if block.get("state") in ("applying", "removing"):
                raise ValueError("An operation is already running for this domain")
            if host_ids is None:
                targets = self._retry_targets(block)
            else:
                wanted = set(host_ids)
                targets = [
                    host_id
                    for host_id in block.get("hosts", {})
                    if host_id in wanted
                ]
            if not targets:
                raise ValueError("No failed hosts to retry")
            updated = await self._launch(block, targets, reason)
            self._watch(updated["id"], updated["last_run_id"])
            return updated

    async def retry_all_failed(self) -> dict:
        """Retry every failed host across all blocks that are not already running."""
        async with self._operation_lock:
            launched: list[dict] = []
            skipped: list[dict] = []
            for block in self.store.list():
                if block.get("lock_mode") == "password":
                    continue
                if block.get("state") in ("applying", "removing"):
                    skipped.append({"domain": block.get("domain"), "reason": "already running"})
                    continue
                if block.get("action") == "remove":
                    source = block.get("pending_host_ids") or [
                        host_id
                        for host_id, entry in block.get("hosts", {}).items()
                        if entry.get("status") == "success"
                    ]
                else:
                    source = list(block.get("hosts", {}))
                targets = [
                    host_id
                    for host_id in source
                    if block.get("hosts", {}).get(host_id, {}).get("status") != "success"
                ]
                if not targets:
                    continue
                updated = await self._launch(block, targets)
                self._watch(updated["id"], updated["last_run_id"])
                launched.append(
                    {"id": updated["id"], "domain": block.get("domain"), "hosts": len(targets)}
                )
            return {
                "launched": launched,
                "skipped": skipped,
                "total_hosts": sum(item["hosts"] for item in launched),
            }

    async def remove(self, block_id: str) -> dict:
        async with self._operation_lock:
            block = self.store.get(block_id)
            if block is None:
                raise ValueError("Block not found")
            if block.get("state") in ("applying", "removing"):
                raise ValueError("An operation is already running for this domain")
            if block.get("lock_mode") == "password":
                await self.store.delete(block_id)
                await self._broadcast_updated()
                return {"id": block_id, "domain": block["domain"], "deleted": True}
            block["action"] = "remove"
            successful = [
                host_id
                for host_id, entry in block.get("hosts", {}).items()
                if entry.get("status") == "success"
            ]
            enabled = {h["id"] for h in self._target_hosts()}
            targets = [host_id for host_id in successful if host_id in enabled]
            if not targets:
                await self.store.delete(block_id)
                await self._broadcast_updated()
                return {"id": block_id, "domain": block["domain"], "deleted": True}
            await self.store.update(
                block_id, {"action": "remove", "state": "removing", "pending_host_ids": targets}
            )
            block["action"] = "remove"
            updated = await self._launch(block, targets)
            self._watch(updated["id"], updated["last_run_id"])
            return updated
