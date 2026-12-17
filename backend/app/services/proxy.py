from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets as pysecrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.config import DEFAULT_PASSWORD_LOCK_MESSAGE

logger = logging.getLogger("app.proxy")

UNLOCK_SECRET_KEY = "blocks:unlock-password"
ATTEMPT_WINDOW_SECONDS = 300
MAX_ATTEMPTS = 5

_BASE_DIR = Path(__file__).resolve().parents[2]
_PROXY_DIR = _BASE_DIR / "proxy"


class _PacHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _PacHandler(BaseHTTPRequestHandler):
    server_version = "FleetPac/1.0"

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        service = getattr(self.server, "service", None)
        path = self.path.split("?", 1)[0]
        if service is None:
            self.send_error(503)
            return
        if path in ("/fleet.pac", "/proxy.pac"):
            body = service.build_pac().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ns-proxy-autoconfig")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/__fleet_health":
            body = b"ok\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def log_message(self, fmt: str, *args) -> None:
        logger.debug("pac: " + fmt, *args)


class ProxyService:
    """Owns the password-lock CA, PAC server, mitmproxy process and grants."""

    def __init__(self, config, store, secrets, settings_provider=None):
        self.config = config
        self.store = store
        self.secrets = secrets
        self._settings_provider = settings_provider

        self.api_token = ""
        self.ca_thumbprint = ""
        self._ready = False
        self._running = False
        self._process: Optional[asyncio.subprocess.Process] = None
        self._supervisor: Optional[asyncio.Task] = None
        self._log_handle = None
        self._error: Optional[str] = None
        self._pac_server: Optional[_PacHttpServer] = None
        self._pac_thread: Optional[threading.Thread] = None
        self._pac_error: Optional[str] = None
        self._attempts: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._audit_lock = threading.Lock()

    # ------------------------------------------------------------------ setup

    def ensure_ready(self) -> None:
        if self._ready:
            return
        cfg = self.config
        cfg.proxy_dir.mkdir(parents=True, exist_ok=True)
        cfg.proxy_confdir.mkdir(parents=True, exist_ok=True)

        if cfg.proxy_api_token_path.exists():
            self.api_token = cfg.proxy_api_token_path.read_text("utf-8").strip()
        if not self.api_token:
            self.api_token = pysecrets.token_urlsafe(32)
            cfg.proxy_api_token_path.write_text(self.api_token, "utf-8")

        ca_file = cfg.proxy_confdir / "mitmproxy-ca.pem"
        cert_file = cfg.proxy_ca_cert_path
        if not ca_file.exists() or not cert_file.exists():
            self._generate_ca(ca_file, cert_file)
        try:
            cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
            self.ca_thumbprint = cert.fingerprint(hashes.SHA1()).hex().upper()
        except Exception:
            self.ca_thumbprint = ""
        self._ready = True

    def _generate_ca(self, ca_file: Path, cert_file: Path) -> None:
        cfg = self.config
        logger.info("generating fleet proxy CA")
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name(
            [
                x509.NameAttribute(NameOID.COMMON_NAME, cfg.proxy_ca_name),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Fleet Dashboard"),
            ]
        )
        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                critical=False,
            )
            .sign(key, hashes.SHA256())
        )
        key_pem = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        cert_pem = cert.public_bytes(serialization.Encoding.PEM)
        # mitmproxy reads the private key and certificate from this file.
        ca_file.write_bytes(key_pem + cert_pem)
        (cfg.proxy_confdir / "mitmproxy-ca-cert.pem").write_bytes(cert_pem)
        (cfg.proxy_confdir / "mitmproxy-ca-cert.cer").write_bytes(
            cert.public_bytes(serialization.Encoding.DER)
        )
        cert_file.write_bytes(cert_pem)

    # ------------------------------------------------------------- passwords

    def has_unlock_password(self) -> bool:
        return bool(self.secrets.get(UNLOCK_SECRET_KEY))

    def set_unlock_password(self, current: Optional[str], new: str, user: str = "") -> None:
        self.ensure_ready()
        new = (new or "").strip()
        if not new:
            raise ValueError("Enter an unlock password")
        existing = self.secrets.get(UNLOCK_SECRET_KEY)
        if existing and not self._verify(existing, current or ""):
            raise ValueError("Current unlock password is incorrect")
        self.secrets.set(UNLOCK_SECRET_KEY, self._hash(new))
        self.audit("password_changed", user=user)

    def _hash(self, value: str) -> str:
        from argon2 import PasswordHasher

        return PasswordHasher().hash(value)

    @staticmethod
    def _verify(encoded: str, value: str) -> bool:
        from argon2 import PasswordHasher
        from argon2.exceptions import VerificationError

        try:
            return PasswordHasher().verify(encoded, value)
        except (VerificationError, Exception):
            return False

    def verify_unlock(self, domain: str, client_ip: str, password: str) -> dict:
        self.ensure_ready()
        block = self._find_password_block(domain)
        if block is None:
            return {"ok": False, "error": "This domain is not password-locked"}
        apex = block["domain"]
        key = (client_ip or "unknown", apex)
        now = time.time()
        queue = self._attempts[key]
        while queue and now - queue[0] > ATTEMPT_WINDOW_SECONDS:
            queue.popleft()
        if len(queue) >= MAX_ATTEMPTS:
            self.audit("rate_limited", domain=apex, client_ip=client_ip)
            return {"ok": False, "error": "Too many attempts. Try again shortly."}

        encoded = self.secrets.get(UNLOCK_SECRET_KEY)
        if not encoded:
            return {"ok": False, "error": "No unlock password is configured"}
        if not self._verify(encoded, password):
            queue.append(now)
            self.audit("denied", domain=apex, client_ip=client_ip)
            return {"ok": False, "error": "Incorrect password"}

        queue.clear()
        expires_at = int(now) + max(1, int(self.config.proxy_grant_hours)) * 3600
        payload = f"{apex}|{expires_at}"
        signature = hmac.new(
            self.api_token.encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        token = base64.urlsafe_b64encode(f"{payload}|{signature}".encode("utf-8")).decode(
            "ascii"
        ).rstrip("=")
        self.audit("allowed", domain=apex, client_ip=client_ip, expires_at=expires_at)
        return {"ok": True, "token": token, "expires_at": expires_at, "domain": apex}

    def _find_password_block(self, domain: str) -> Optional[dict]:
        wanted = (domain or "").strip().lower().rstrip(".")
        for block in self.password_blocks():
            names = [str(name).lower().rstrip(".") for name in block.get("names") or [block.get("domain")]]
            if wanted == str(block.get("domain", "")).lower().rstrip(".") or wanted in names:
                return block
        return None

    def password_blocks(self) -> list[dict]:
        return [
            block
            for block in self.store.list()
            if block.get("lock_mode") == "password" and block.get("action") == "add"
        ]

    # ------------------------------------------------------------------- pac

    @property
    def proxy_url(self) -> str:
        return f"http://{self.config.proxy_public_host}:{self.config.proxy_port}"

    @property
    def pac_url(self) -> str:
        return (
            f"http://{self.config.proxy_public_host}:{self.config.proxy_pac_port}/fleet.pac"
        )

    @property
    def allowed_networks(self) -> list[str]:
        return [
            item.strip()
            for item in str(self.config.proxy_allowed_networks).split(",")
            if item.strip()
        ]

    def build_pac(self, blocks: Optional[list[dict]] = None) -> str:
        blocks = self.password_blocks() if blocks is None else blocks
        names: list[str] = []
        for block in blocks:
            for name in block.get("names") or [block.get("domain")]:
                if name and name not in names:
                    names.append(name)
        proxy = f"{self.config.proxy_public_host}:{self.config.proxy_port}"
        locked = ", ".join(json.dumps(name) for name in names)
        return f"""function FindProxyForURL(url, host) {{
  host = host.toLowerCase();
  if (host.length > 1 && host.charAt(host.length - 1) === '.') {{
    host = host.slice(0, -1);
  }}
  var locked = [{locked}];
  for (var i = 0; i < locked.length; i++) {{
    if (host === locked[i]) return "PROXY {proxy}; DIRECT";
  }}
  return "DIRECT";
}}
"""

    def password_lock_message(self) -> str:
        message = ""
        if self._settings_provider is not None:
            try:
                settings = self._settings_provider()
                if isinstance(settings, dict):
                    message = str(settings.get("password_lock_message") or "").strip()
            except Exception:
                message = ""
        return message or DEFAULT_PASSWORD_LOCK_MESSAGE

    def state_payload(self) -> dict:
        blocks = self.password_blocks()
        return {
            "domains": [
                {
                    "domain": block.get("domain"),
                    "names": block.get("names") or [block.get("domain")],
                }
                for block in blocks
            ],
            "pac": self.build_pac(blocks),
            "allowed_networks": self.allowed_networks,
            "grant_hours": max(1, int(self.config.proxy_grant_hours)),
            "message": self.password_lock_message(),
        }

    # ---------------------------------------------------------------- process

    def _proxy_command(self) -> tuple[Optional[list[str]], Optional[str]]:
        addon = _PROXY_DIR / "addon.py"
        if not addon.exists():
            return None, f"proxy addon not found at {addon}"
        venv = _PROXY_DIR / ".venv" / "Scripts"
        mitmdump = venv / "mitmdump.exe"
        python = venv / "python.exe"
        base_args = [
            "-s",
            str(addon),
            "--listen-host",
            "0.0.0.0",
            "--listen-port",
            str(self.config.proxy_port),
            "--set",
            f"confdir={self.config.proxy_confdir}",
            "--set",
            "block_global=false",
            "--set",
            "flow_detail=0",
        ]
        if mitmdump.exists():
            return [str(mitmdump), *base_args], None
        if python.exists():
            return [
                str(python),
                "-c",
                "from mitmproxy.tools.main import mitmdump; mitmdump()",
                *base_args,
            ], None
        return None, "mitmproxy is not installed (backend/proxy/.venv missing)"

    async def _spawn(self) -> bool:
        if self._process is not None and self._process.returncode is None:
            return True
        self.ensure_ready()
        cmd, error = self._proxy_command()
        if not cmd:
            self._error = error
            logger.warning("proxy not started: %s", error)
            return False

        env = dict(os.environ)
        env.update(
            {
                "FLEET_API_BASE": self.config.proxy_api_base.rstrip("/"),
                "FLEET_API_TOKEN_FILE": str(self.config.proxy_api_token_path),
                "FLEET_PROXY_PORT": str(self.config.proxy_port),
                "FLEET_PROXY_PUBLIC_HOST": self.config.proxy_public_host,
                "FLEET_ALLOWED_NETWORKS": self.config.proxy_allowed_networks,
                "FLEET_GRANT_HOURS": str(self.config.proxy_grant_hours),
                "FLEET_CONFDIR": str(self.config.proxy_confdir),
                "FLEET_PAC_URL": self.pac_url,
                "PYTHONUNBUFFERED": "1",
            }
        )
        try:
            self.config.proxy_log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_handle = open(self.config.proxy_log_path, "ab", buffering=0)
            self._process = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(_PROXY_DIR),
                env=env,
                stdout=self._log_handle,
                stderr=self._log_handle,
            )
            self._error = None
            logger.info("proxy started pid=%s port=%s", self._process.pid, self.config.proxy_port)
            return True
        except Exception as exc:  # pragma: no cover - environment dependent
            self._error = str(exc)
            logger.warning("proxy failed to start: %s", exc)
            self._close_log()
            self._process = None
            return False

    def _close_log(self) -> None:
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except Exception:
                pass
            self._log_handle = None

    async def _supervise(self) -> None:
        while self._running:
            ok = await self._spawn()
            if not ok or self._process is None:
                await asyncio.sleep(15)
                continue
            process = self._process
            code = await process.wait()
            self._process = None
            self._close_log()
            if not self._running:
                break
            logger.warning("proxy exited with code %s; restarting", code)
            await asyncio.sleep(5)

    def _start_pac_server(self) -> None:
        if self._pac_server is not None:
            return
        try:
            server = _PacHttpServer(
                ("0.0.0.0", int(self.config.proxy_pac_port)),
                _PacHandler,
            )
            server.service = self  # type: ignore[attr-defined]
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.5},
                daemon=True,
                name="fleet-pac",
            )
            thread.start()
            self._pac_server = server
            self._pac_thread = thread
            self._pac_error = None
            logger.info("PAC server listening on 0.0.0.0:%s", self.config.proxy_pac_port)
        except Exception as exc:
            self._pac_error = str(exc)
            logger.warning("PAC server failed to start: %s", exc)

    def _stop_pac_server(self) -> None:
        server = self._pac_server
        thread = self._pac_thread
        self._pac_server = None
        self._pac_thread = None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        if thread is not None:
            thread.join(timeout=3)

    async def start(self) -> None:
        if not self.config.proxy_enabled:
            return
        if self._running and self._supervisor and not self._supervisor.done():
            return
        try:
            self.ensure_ready()
        except Exception as exc:
            self._error = str(exc)
            logger.warning("proxy setup failed: %s", exc)
            return
        self._start_pac_server()
        self._running = True
        self._supervisor = asyncio.create_task(self._supervise())

    async def stop(self) -> None:
        self._running = False
        supervisor = self._supervisor
        self._supervisor = None
        if supervisor is not None:
            supervisor.cancel()
            try:
                await supervisor
            except (asyncio.CancelledError, Exception):
                pass
        process = self._process
        self._process = None
        if process is not None and process.returncode is None:
            try:
                process.terminate()
                await asyncio.wait_for(process.wait(), timeout=5)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
        self._close_log()
        self._stop_pac_server()

    async def status(self) -> dict:
        try:
            self.ensure_ready()
        except Exception as exc:
            return {
                "enabled": bool(self.config.proxy_enabled),
                "running": False,
                "healthy": False,
                "port": self.config.proxy_port,
                "proxy_url": self.proxy_url,
                "pac_url": self.pac_url,
                "pac_running": False,
                "ca_ready": False,
                "ca_thumbprint": "",
                "ca_download_url": "/api/proxy/ca",
                "domains": 0,
                "has_unlock_password": False,
                "grant_hours": max(1, int(self.config.proxy_grant_hours)),
                "allowed_networks": self.allowed_networks,
                "error": str(exc),
            }
        running = self._process is not None and self._process.returncode is None
        healthy = await self._healthy() if running else False
        return {
            "enabled": bool(self.config.proxy_enabled),
            "running": running,
            "healthy": healthy,
            "port": self.config.proxy_port,
            "proxy_url": self.proxy_url,
            "pac_url": self.pac_url,
            "pac_running": self._pac_server is not None,
            "ca_ready": self.config.proxy_ca_cert_path.exists(),
            "ca_thumbprint": self.ca_thumbprint,
            "ca_download_url": "/api/proxy/ca",
            "domains": len(self.password_blocks()),
            "has_unlock_password": self.has_unlock_password(),
            "grant_hours": max(1, int(self.config.proxy_grant_hours)),
            "allowed_networks": self.allowed_networks,
            "error": self._error or self._pac_error,
        }

    async def _healthy(self) -> bool:
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", int(self.config.proxy_port)),
                timeout=1.5,
            )
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            return True
        except Exception:
            return False

    # --------------------------------------------------------------- rollout

    def build_setup_script(self) -> str:
        self.ensure_ready()
        ca_b64 = base64.b64encode(self.config.proxy_ca_cert_path.read_bytes()).decode("ascii")
        pac_url = self.pac_url
        thumbprint = self.ca_thumbprint
        script = r"""$ErrorActionPreference = 'Stop'
$dir = 'C:\ProgramData\Fleet'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$caPath = Join-Path $dir 'fleet-ca.crt'
[IO.File]::WriteAllBytes($caPath, [Convert]::FromBase64String('__CA_B64__'))
certutil -addstore -f Root $caPath | Out-Null
if ($LASTEXITCODE -ne 0) { throw "certutil failed with exit code $LASTEXITCODE" }
$installed = Get-ChildItem Cert:\LocalMachine\Root | Where-Object { $_.Thumbprint -eq '__THUMBPRINT__' }
if (-not $installed) { throw 'Fleet proxy CA was not installed into the machine root store' }

$pacUrl = '__PAC_URL__'

# Machine-wide proxy auto-config (WinINET / other browsers)
$is = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\CurrentVersion\Internet Settings'
if (-not (Test-Path -LiteralPath $is)) { New-Item -Path $is -Force | Out-Null }
Set-ItemProperty -Path $is -Name AutoConfigURL -Value $pacUrl
Set-ItemProperty -Path $is -Name ProxySettingsPerUser -Value 0 -Type DWord

# Chrome policy. Never recreate an existing key: New-Item -Force deletes every
# value in the key, including the Chrome lock policy.
$chrome = 'HKLM:\SOFTWARE\Policies\Google\Chrome'
if (-not (Test-Path -LiteralPath $chrome)) { New-Item -Path $chrome -Force | Out-Null }
Set-ItemProperty -Path $chrome -Name ProxyMode -Value 'pac_script'
Set-ItemProperty -Path $chrome -Name ProxyPacUrl -Value $pacUrl
Set-ItemProperty -Path $chrome -Name ProxyPacMandatory -Value 0 -Type DWord
Set-ItemProperty -Path $chrome -Name DnsOverHttpsMode -Value 'off'
Set-ItemProperty -Path $chrome -Name QuicAllowed -Value 0 -Type DWord
# End the browser session when the last window closes: the password-lock
# grant is a session cookie. BackgroundModeEnabled is honored on unmanaged
# devices; RestoreOnStartup is a sensitive policy, ignored on unmanaged
# Chrome/Edge and applied when the device is domain-joined/enrolled.
Set-ItemProperty -Path $chrome -Name RestoreOnStartup -Value 5 -Type DWord
Set-ItemProperty -Path $chrome -Name BackgroundModeEnabled -Value 0 -Type DWord

# Edge policy
$edge = 'HKLM:\SOFTWARE\Policies\Microsoft\Edge'
if (-not (Test-Path -LiteralPath $edge)) { New-Item -Path $edge -Force | Out-Null }
Set-ItemProperty -Path $edge -Name ProxyMode -Value 'pac_script'
Set-ItemProperty -Path $edge -Name ProxyPacUrl -Value $pacUrl
Set-ItemProperty -Path $edge -Name ProxyPacMandatory -Value 0 -Type DWord
Set-ItemProperty -Path $edge -Name DnsOverHttpsMode -Value 'off'
Set-ItemProperty -Path $edge -Name QuicAllowed -Value 0 -Type DWord
Set-ItemProperty -Path $edge -Name RestoreOnStartup -Value 5 -Type DWord
Set-ItemProperty -Path $edge -Name BackgroundModeEnabled -Value 0 -Type DWord
Set-ItemProperty -Path $edge -Name StartupBoostEnabled -Value 0 -Type DWord

# Firefox policy (only when Firefox is installed)
$ffRoots = @('C:\Program Files\Mozilla Firefox', 'C:\Program Files (x86)\Mozilla Firefox')
foreach ($ffRoot in $ffRoots) {
  if (Test-Path $ffRoot) {
    $ffDir = Join-Path $ffRoot 'distribution'
    New-Item -ItemType Directory -Force -Path $ffDir | Out-Null
    $ff = @{
      policies = @{
        Proxy = @{ Mode = 'autoConfig'; AutoConfigURL = $pacUrl; Locked = $true }
        Certificates = @{ ImportEnterpriseRoots = $true }
        DNSOverHTTPS = @{ Enabled = $false; Locked = $true }
        Preferences = @{
          'browser.startup.page' = @{ Value = 1; Status = 'locked' }
          'browser.sessionstore.resume_from_crash' = @{ Value = $false; Status = 'locked' }
          'browser.sessionstore.resume_session_once' = @{ Value = $false; Status = 'locked' }
        }
      }
    } | ConvertTo-Json -Depth 6
    $ffPath = Join-Path $ffDir 'policies.json'
    [IO.File]::WriteAllText($ffPath, $ff, (New-Object System.Text.UTF8Encoding($false)))
  }
}

# WinHTTP follows the IE/WinINET settings where possible.
try { netsh winhttp import proxy source=ie | Out-Null } catch { }

$marker = @{
  pac = $pacUrl
  thumbprint = '__THUMBPRINT__'
  installed_at = (Get-Date).ToString('o')
} | ConvertTo-Json
Set-Content -Path (Join-Path $dir 'proxy-setup.json') -Value $marker -Encoding UTF8
Write-Output "fleet-proxy ok $env:COMPUTERNAME pac=$pacUrl ca=$('__THUMBPRINT__')"
"""
        return (
            script.replace("__CA_B64__", ca_b64)
            .replace("__PAC_URL__", pac_url)
            .replace("__THUMBPRINT__", thumbprint)
        )

    def build_uninstall_script(self) -> str:
        self.ensure_ready()
        thumbprint = self.ca_thumbprint
        script = r"""$ErrorActionPreference = 'SilentlyContinue'
$dir = 'C:\ProgramData\Fleet'
$marker = Join-Path $dir 'proxy-setup.json'
certutil -delstore Root '__THUMBPRINT__' | Out-Null
$is = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\CurrentVersion\Internet Settings'
Remove-ItemProperty -Path $is -Name AutoConfigURL -ErrorAction SilentlyContinue
Remove-ItemProperty -Path $is -Name ProxySettingsPerUser -ErrorAction SilentlyContinue
foreach ($browser in @('Google\Chrome', 'Microsoft\Edge')) {
  $key = "HKLM:\SOFTWARE\Policies\$browser"
  foreach ($name in @(
    'ProxyMode', 'ProxyPacUrl', 'ProxyPacMandatory', 'DnsOverHttpsMode', 'QuicAllowed',
    'RestoreOnStartup', 'BackgroundModeEnabled', 'StartupBoostEnabled'
  )) {
    Remove-ItemProperty -Path $key -Name $name -ErrorAction SilentlyContinue
  }
}
$ffPolicies = @(
  'C:\Program Files\Mozilla Firefox\distribution\policies.json',
  'C:\Program Files (x86)\Mozilla Firefox\distribution\policies.json'
)
if (Test-Path $marker) {
  foreach ($path in $ffPolicies) {
    if (Test-Path $path) { Remove-Item -LiteralPath $path -Force }
  }
}
Remove-Item -LiteralPath (Join-Path $dir 'fleet-ca.crt') -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
try { netsh winhttp reset proxy | Out-Null } catch { }
Write-Output "fleet-proxy removed $env:COMPUTERNAME"
"""
        return script.replace("__THUMBPRINT__", thumbprint)

    # ----------------------------------------------------------------- audit

    def audit(self, event: str, **fields) -> None:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
            **fields,
        }
        try:
            self.config.proxy_audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self._audit_lock:
                with open(self.config.proxy_audit_path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record) + "\n")
        except Exception:
            pass

    def read_audit(self, limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit or 50), 500))
        path = self.config.proxy_audit_path
        if not path.exists():
            return []
        try:
            lines = path.read_text("utf-8", errors="replace").splitlines()
        except Exception:
            return []
        events: list[dict] = []
        for line in lines[-limit:]:
            try:
                record = json.loads(line)
            except Exception:
                continue
            if isinstance(record, dict):
                events.append(record)
        events.reverse()
        return events


__all__ = ["ProxyService", "UNLOCK_SECRET_KEY"]
