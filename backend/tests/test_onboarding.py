from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import onboarding
from app.main import app
from app.security import require_user


class FakeRequest:
    def __init__(self, host: str) -> None:
        self.client = SimpleNamespace(host=host)


def test_client_ip_normalizes_mapped_ipv4():
    ip, is_local = onboarding._client_ip(FakeRequest("::ffff:10.0.0.108"), "10.0.0.107")
    assert ip == "10.0.0.108"
    assert is_local is False


def test_client_ip_loopback_uses_server_address():
    ip, is_local = onboarding._client_ip(FakeRequest("127.0.0.1"), "10.0.0.107")
    assert ip == "10.0.0.107"
    assert is_local is True


def test_server_lan_ip_returns_string():
    assert isinstance(onboarding._server_lan_ip(), str)


def test_client_info_is_public_and_complete():
    with TestClient(app) as client:
        response = client.get("/api/onboarding/client-info")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "client_ip",
        "server_ip",
        "server_hostname",
        "is_local",
        "bootstrap_url",
        "ssh_port",
    }
    assert body["bootstrap_url"] == "/api/onboarding/bootstrap.bat"


def test_bootstrap_bat_download():
    with TestClient(app) as client:
        response = client.get("/api/onboarding/bootstrap.bat")
    assert response.status_code == 200
    assert "bootstrap-target.bat" in response.headers.get("content-disposition", "")
    assert response.text.startswith("@echo off")
    assert "#:PS1" + "_BEGIN" in response.text
    assert "OpenSSH.Server" in response.text


def test_bootstrap_script_download():
    with TestClient(app) as client:
        response = client.get("/api/onboarding/bootstrap.ps1")
    assert response.status_code == 200
    assert "bootstrap-target.ps1" in response.headers.get("content-disposition", "")
    assert "OpenSSH.Server" in response.text


def test_bootstrap_bat_embeds_current_ps1():
    """The .bat is generated from the .ps1; catch drift between the two files."""
    bat = onboarding._BOOTSTRAP_BAT_PATH.read_text(encoding="ascii")
    marker = "#:PS1" + "_BEGIN"
    embedded = bat.split(marker, 1)[1].strip()
    assert embedded == onboarding._BOOTSTRAP_PATH.read_text(encoding="ascii").strip()


def test_fleet_ca_is_404_when_tls_is_off(monkeypatch):
    monkeypatch.setattr(onboarding.ctx.config, "tls_enabled", False)
    with TestClient(app) as client:
        response = client.get("/api/onboarding/fleet-ca.crt")
    assert response.status_code == 404


def test_fleet_ca_download_when_tls_is_on(monkeypatch, tmp_path):
    ca = tmp_path / "fleet-ca.crt"
    ca.write_text(
        "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", encoding="ascii"
    )
    monkeypatch.setattr(onboarding.ctx.config, "tls_enabled", True)
    monkeypatch.setattr(onboarding.ctx.config, "tls_cafile", ca)

    with TestClient(app) as client:
        response = client.get("/api/onboarding/fleet-ca.crt")

    assert response.status_code == 200
    assert "fleet-ca.crt" in response.headers.get("content-disposition", "")
    assert response.text.startswith("-----BEGIN CERTIFICATE-----")


def test_this_pc_requires_auth():
    with TestClient(app) as client:
        response = client.get("/api/onboarding/this-pc")
    assert response.status_code == 401


def test_find_existing_matches_host(monkeypatch):
    hosts = [
        {"id": "h1", "display_name": "Lab PC", "host": "10.0.0.108", "auth": {}},
        {"id": "h2", "display_name": "Other", "host": "10.0.0.50", "auth": {}},
    ]
    monkeypatch.setattr(onboarding.ctx, "inventory", SimpleNamespace(hosts=lambda: hosts))
    found = onboarding._find_existing("10.0.0.108")
    assert found is not None
    assert found["id"] == "h1"
    assert onboarding._find_existing("10.0.0.200") is None


def test_this_pc_authenticated_reports_no_match(monkeypatch):
    monkeypatch.setattr(onboarding, "_server_lan_ip", lambda: "10.0.0.107")
    monkeypatch.setattr(onboarding.ctx, "inventory", SimpleNamespace(hosts=lambda: []))
    app.dependency_overrides[require_user] = lambda: "admin"
    try:
        with TestClient(app) as client:
            response = client.get("/api/onboarding/this-pc")
    finally:
        app.dependency_overrides.pop(require_user, None)
    assert response.status_code == 200
    assert response.json()["existing_host"] is None
