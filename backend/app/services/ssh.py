from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Awaitable, Callable, Optional

import asyncssh

from app.secrets_store import SecretsStore
from app.utils import shell as shell_utils

StreamCallback = Optional[Callable[[str], Awaitable[None]]]

TEST_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$id = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object System.Security.Principal.WindowsPrincipal($id)
$isAdmin = $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
$os = Get-CimInstance Win32_OperatingSystem
[pscustomobject]@{
  user       = $id.Name
  hostname   = $env:COMPUTERNAME
  os         = $os.Caption
  version    = $os.Version
  powershell = $PSVersionTable.PSVersion.ToString()
  is_admin   = [bool]$isAdmin
} | ConvertTo-Json -Compress
"""


class SSHError(Exception):
    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


class SSHService:
    def __init__(self, secrets: SecretsStore, known_hosts_path: Path, settings_provider):
        self.secrets = secrets
        self.known_hosts_path = known_hosts_path
        self._settings_provider = settings_provider
        self.known_hosts_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.known_hosts_path.exists():
            self.known_hosts_path.write_text("", "utf-8")
        self._repair_known_hosts()

    def _repair_known_hosts(self) -> None:
        """Rewrite entries corrupted by older versions that used bytes repr.

        ``SSHKey.export_public_key()`` returns bytes; formatting it into an
        f-string produced lines like ``host b'ssh-rsa AAAA...'`` which asyncssh
        cannot parse on the next connection.
        """
        try:
            text = self.known_hosts_path.read_text("utf-8")
        except OSError:
            return
        if " b'" not in text:
            return
        lines: list[str] = []
        for line in text.splitlines():
            marker = " b'"
            if marker in line:
                host, _, rest = line.partition(marker)
                cleaned_rest = rest.rstrip("'")
                lines.append(host + " " + cleaned_rest)
            elif line.strip():
                lines.append(line)
        cleaned = [line for line in lines if line.strip()]
        self.known_hosts_path.write_text("\n".join(cleaned) + ("\n" if cleaned else ""), "utf-8")

    def _settings(self) -> dict:
        try:
            return self._settings_provider() or {}
        except Exception:
            return {}

    def _credentials(self, rec: dict) -> tuple[dict, str]:
        auth = rec.get("auth") or {}
        atype = auth.get("type", "password")
        kwargs: dict = {}
        if atype == "key":
            key_path = auth.get("key_path")
            if not key_path:
                raise SSHError("No SSH key path configured for this host", "auth")
            expanded = str(Path(key_path).expanduser())
            if not Path(expanded).exists():
                raise SSHError(f"SSH key file not found: {expanded}", "auth")
            kwargs["client_keys"] = [expanded]
            passphrase = auth.get("passphrase")
            if passphrase is None and auth.get("passphrase_ref"):
                passphrase = self.secrets.get(auth.get("passphrase_ref"))
            if passphrase:
                kwargs["passphrase"] = passphrase
        else:
            password = auth.get("password")
            if password is None and auth.get("secret_ref"):
                password = self.secrets.get(auth.get("secret_ref"))
            if password is None:
                raise SSHError("No password stored for this host", "auth")
            kwargs["password"] = password
        return kwargs, atype

    def _connect_kwargs(self, rec: dict) -> tuple[dict, str]:
        policy = self._settings().get("host_key_policy", "pin")
        auth_kwargs, _ = self._credentials(rec)
        kwargs = {
            "host": rec["host"],
            "port": int(rec.get("port", 22)),
            "username": rec["username"],
            "connect_timeout": 30,
            "login_timeout": 45,
        }
        kwargs.update(auth_kwargs)
        if policy == "accept":
            kwargs["known_hosts"] = None
        else:
            kwargs["known_hosts"] = str(self.known_hosts_path)
        return kwargs, policy

    async def _connect(self, rec: dict) -> asyncssh.SSHClientConnection:
        kwargs, policy = self._connect_kwargs(rec)
        try:
            return await asyncssh.connect(**kwargs)
        except asyncssh.HostKeyNotVerifiable as exc:
            if policy != "pin":
                raise SSHError("Host key does not match known_hosts", "hostkey") from exc
            tofukwargs = dict(kwargs)
            tofukwargs["known_hosts"] = None
            conn = await asyncssh.connect(**tofukwargs)
            self._remember_host_key(rec["host"], int(rec.get("port", 22)), conn)
            return conn
        except asyncssh.PermissionDenied as exc:
            raise SSHError("Authentication failed (check username/password/key)", "auth") from exc
        except (asyncio.TimeoutError, asyncssh.TimeoutError) as exc:
            raise SSHError("Connection timed out", "timeout") from exc
        except (OSError, asyncssh.Error) as exc:
            raise SSHError(f"Connection failed: {exc}", "unreachable") from exc

    def _remember_host_key(self, host: str, port: int, conn: asyncssh.SSHClientConnection) -> None:
        try:
            key = conn.get_server_host_key()
            if key is None:
                return
            host_part = host if port == 22 else f"[{host}]:{port}"
            public = key.export_public_key()
            if isinstance(public, bytes):
                public = public.decode("ascii", "replace")
            public = public.strip()
            line = f"{host_part} {public}\n"
            with self.known_hosts_path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except Exception:
            pass

    async def _upload(self, conn: asyncssh.SSHClientConnection, remote_path: str, payload: str, shell: str) -> None:
        if shell_utils.normalize_shell(shell) == "powershell":
            data = b"\xef\xbb\xbf" + payload.encode("utf-8")
        else:
            data = payload.encode("utf-8")
        async with conn.start_sftp_client() as sftp:
            # Binary mode: we already encoded the payload (with a UTF-8 BOM for PowerShell).
            async with sftp.open(remote_path, "wb") as fh:
                await fh.write(data)

    async def _delete(self, conn: asyncssh.SSHClientConnection, remote_path: str) -> None:
        try:
            async with conn.start_sftp_client() as sftp:
                await sftp.remove(remote_path)
        except Exception:
            pass

    async def _run_on_conn(
        self,
        conn: asyncssh.SSHClientConnection,
        script: str,
        shell: str,
        exec_flags: str,
        on_stdout: StreamCallback = None,
        on_stderr: StreamCallback = None,
    ) -> tuple[Optional[int], str, str]:
        shell = shell_utils.normalize_shell(shell)
        remote_path = shell_utils.remote_temp_path(shell)
        payload = shell_utils.build_payload(script, shell)
        out_buf: list[str] = []
        err_buf: list[str] = []

        await self._upload(conn, remote_path, payload, shell)
        command = shell_utils.build_command(shell, remote_path, exec_flags)

        async def pump(reader, callback: StreamCallback, buf: list[str]) -> None:
            while True:
                try:
                    chunk = await reader.read(32768)
                except Exception:
                    break
                if not chunk:
                    break
                buf.append(chunk)
                if callback is not None:
                    try:
                        await callback(chunk)
                    except Exception:
                        pass

        process = None
        try:
            process = await conn.create_process(command, encoding="utf-8", errors="replace")
            await asyncio.gather(
                pump(process.stdout, on_stdout, out_buf),
                pump(process.stderr, on_stderr, err_buf),
            )
            await process.wait()
            return process.exit_status, "".join(out_buf), "".join(err_buf)
        finally:
            if process is not None:
                try:
                    process.close()
                except Exception:
                    pass
            await self._delete(conn, remote_path)

    async def forward_tcp(
        self,
        rec: dict,
        remote_host: str,
        remote_port: int,
    ) -> tuple[asyncssh.SSHClientConnection, asyncssh.SSHListener]:
        """Open an SSH connection and a loopback listener tunnelled to ``remote_host:remote_port``.

        The listener binds to 127.0.0.1 on an ephemeral port on this machine, so
        the forwarded service stays unreachable from the LAN even though the
        dashboard itself is.
        """
        conn = await self._connect(rec)
        try:
            listener = await conn.forward_local_port("127.0.0.1", 0, remote_host, int(remote_port))
        except (OSError, asyncssh.Error) as exc:
            conn.close()
            try:
                await conn.wait_closed()
            except Exception:
                pass
            raise SSHError(f"Could not open tunnel to {remote_host}:{remote_port}: {exc}", "unreachable") from exc
        return conn, listener

    async def test_connection(self, rec: dict) -> dict:
        conn = await self._connect(rec)
        try:
            settings = self._settings()
            code, stdout, stderr = await asyncio.wait_for(
                self._run_on_conn(conn, TEST_SCRIPT, "powershell", settings.get("exec_flags", "")),
                timeout=30,
            )
            if code not in (0, None):
                return {"ok": False, "error": (stderr or stdout or f"exit {code}").strip()}
            import json as _json

            try:
                info = _json.loads(stdout.strip().splitlines()[-1])
            except Exception:
                info = {"raw": stdout.strip()}
            return {"ok": True, **info}
        except (asyncio.TimeoutError, asyncssh.TimeoutError):
            return {"ok": False, "error": "Timed out while testing connection"}
        finally:
            conn.close()
            try:
                await conn.wait_closed()
            except Exception:
                pass

    async def exec_script(
        self,
        rec: dict,
        script: str,
        shell: str,
        exec_flags: str,
        timeout: float,
        on_stdout: StreamCallback = None,
        on_stderr: StreamCallback = None,
    ) -> dict:
        start = time.monotonic()
        conn = await self._connect(rec)
        try:
            code, _out, _err = await asyncio.wait_for(
                self._run_on_conn(conn, script, shell, exec_flags, on_stdout, on_stderr),
                timeout=timeout,
            )
            duration_ms = int((time.monotonic() - start) * 1000)
            return {"exit_code": code if code is not None else -1, "duration_ms": duration_ms}
        except (asyncio.TimeoutError, asyncssh.TimeoutError) as exc:
            raise SSHError(f"Command timed out after {int(timeout)}s", "timeout") from exc
        except SSHError:
            raise
        except (OSError, asyncssh.Error) as exc:
            raise SSHError(f"Execution failed: {exc}", "error") from exc
        finally:
            conn.close()
            try:
                await conn.wait_closed()
            except Exception:
                pass
