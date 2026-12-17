from __future__ import annotations

import socket
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from app.context import ctx
from app.security import require_user
from app.serializers import host_public

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])

# docs/ setup scripts resolved from the repository root, independent of CWD.
_DOCS_DIR = Path(__file__).resolve().parents[3] / "docs"
_BOOTSTRAP_PATH = _DOCS_DIR / "bootstrap-target.ps1"
_BOOTSTRAP_BAT_PATH = _DOCS_DIR / "bootstrap-target.bat"
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _normalize_ip(raw: str | None) -> str:
    value = (raw or "").strip()
    if value.lower().startswith("::ffff:"):
        value = value[7:]
    return value


def _server_lan_ip() -> str:
    """Best-effort LAN address of the dashboard host (no packets are sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def _client_ip(request: Request, server_ip: str) -> tuple[str, bool]:
    """Return (address to onboard, is_this_the_dashboard_host)."""
    raw = request.client.host if request.client else ""
    ip = _normalize_ip(raw)
    if not ip or ip in _LOOPBACK or ip.startswith("127."):
        return server_ip, True
    return ip, ip == server_ip


def _payload(request: Request, server_ip: str) -> dict:
    client_ip, is_local = _client_ip(request, server_ip)
    return {
        "client_ip": client_ip,
        "server_ip": server_ip,
        "server_hostname": socket.gethostname(),
        "is_local": is_local,
        "bootstrap_url": "/api/onboarding/bootstrap.bat",
        "ssh_port": 22,
    }


def _find_existing(client_ip: str) -> dict | None:
    target = client_ip.strip().lower()
    for rec in ctx.inventory.hosts():
        if (rec.get("host") or "").strip().lower() == target:
            return host_public(rec, ctx.secrets)
    return None


@router.get("/client-info")
async def client_info(request: Request) -> dict:
    """Public: lets the login page show which address it sees the browser from."""
    return _payload(request, _server_lan_ip())


@router.get("/bootstrap.bat")
async def bootstrap_bat() -> FileResponse:
    """Public: self-elevating batch wrapper with the setup script embedded."""
    if not _BOOTSTRAP_BAT_PATH.is_file():
        raise HTTPException(status_code=404, detail="Bootstrap script not found")
    return FileResponse(
        _BOOTSTRAP_BAT_PATH,
        media_type="application/octet-stream",
        filename="bootstrap-target.bat",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/bootstrap.ps1")
async def bootstrap_script() -> FileResponse:
    """Public: the PowerShell setup script kept in docs/ (for manual runs)."""
    if not _BOOTSTRAP_PATH.is_file():
        raise HTTPException(status_code=404, detail="Bootstrap script not found")
    return FileResponse(
        _BOOTSTRAP_PATH,
        media_type="text/plain",
        filename="bootstrap-target.ps1",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/fleet-ca.crt")
async def fleet_ca() -> FileResponse:
    """Public: the local CA certificate, for trusting the dashboard on a device.

    Certificates are public; only the matching private key is secret. Serving the
    CA lets a phone or tablet install trust without copying files by hand. It is
    only needed on devices that open the dashboard, never on the managed stations.
    """
    path = ctx.config.tls_ca_path
    if not ctx.config.tls_enabled or not path.is_file():
        raise HTTPException(status_code=404, detail="TLS is not enabled")
    return FileResponse(
        path,
        media_type="application/x-x509-ca-cert",
        filename="fleet-ca.crt",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/this-pc")
async def this_pc(request: Request, user: str = Depends(require_user)) -> dict:
    payload = _payload(request, _server_lan_ip())
    payload["existing_host"] = _find_existing(payload["client_ip"])
    return payload
