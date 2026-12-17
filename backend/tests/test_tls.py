"""TLS gate: certificate generation, config wiring, and tray launch flags."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

from cryptography import x509

from app.config import AppConfig
from app.scripts.make_certs import build_certificates

TRAY_DIR = Path(__file__).resolve().parents[2] / "tray"
sys.path.insert(0, str(TRAY_DIR))

import fleet_tray  # noqa: E402


def _config(**overrides) -> AppConfig:
    return AppConfig(_env_file=None, **overrides)


def test_tls_disabled_by_default():
    config = _config()
    assert config.tls_enabled is False
    assert config.tls_cert_path == config.data_dir / "tls" / "fleet-server.crt"
    assert config.tls_key_path == config.data_dir / "tls" / "fleet-server.key"
    assert config.tls_ca_path == config.data_dir / "tls" / "fleet-ca.crt"


def test_tls_paths_accept_overrides():
    config = _config(
        tls_enabled=True,
        tls_certfile=Path("certs/server.crt"),
        tls_keyfile=Path("certs/server.key"),
        tls_cafile=Path("certs/ca.crt"),
    )
    assert config.tls_enabled is True
    assert config.tls_cert_path == Path("certs/server.crt")
    assert config.tls_key_path == Path("certs/server.key")
    assert config.tls_ca_path == Path("certs/ca.crt")


def test_build_certificates_creates_ca_and_leaf(tmp_path):
    paths = build_certificates(tmp_path, extra_hosts=["192.0.2.55"])

    ca = x509.load_pem_x509_certificate(paths["ca_cert"].read_bytes())
    leaf = x509.load_pem_x509_certificate(paths["server_cert"].read_bytes())

    ca_constraints = ca.extensions.get_extension_for_class(x509.BasicConstraints).value
    assert ca_constraints.ca is True
    assert ca_constraints.path_length == 0

    assert leaf.issuer == ca.subject
    assert leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is False

    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "localhost" in san.get_values_for_type(x509.DNSName)
    assert "fleet.local" in san.get_values_for_type(x509.DNSName)
    assert "127.0.0.1" in {str(value) for value in san.get_values_for_type(x509.IPAddress)}
    assert "192.0.2.55" in {
        str(value) for value in san.get_values_for_type(x509.IPAddress)
    }

    validity = leaf.not_valid_after_utc - leaf.not_valid_before_utc
    assert validity.days <= 398


def test_build_certificates_keeps_existing_files(tmp_path):
    first = build_certificates(tmp_path, extra_hosts=["192.0.2.55"])
    original = first["server_cert"].read_bytes()

    second = build_certificates(tmp_path, extra_hosts=["192.0.2.55"])

    assert second["server_cert"] == first["server_cert"]
    assert second["server_cert"].read_bytes() == original


def test_backend_command_adds_tls_flags(monkeypatch, tmp_path):
    monkeypatch.setattr(fleet_tray, "TLS_ENABLED", True)
    monkeypatch.setattr(fleet_tray, "CERT_FILE", tmp_path / "server.crt")
    monkeypatch.setattr(fleet_tray, "KEY_FILE", tmp_path / "server.key")

    command = fleet_tray._backend_command()

    assert "--ssl-certfile" in command
    assert str(tmp_path / "server.crt") in command
    assert "--ssl-keyfile" in command
    assert str(tmp_path / "server.key") in command


def test_backend_command_without_tls(monkeypatch):
    monkeypatch.setattr(fleet_tray, "TLS_ENABLED", False)

    command = fleet_tray._backend_command()

    assert "--ssl-certfile" not in command
    assert "--ssl-keyfile" not in command


def test_scheme_follows_tls_flag(monkeypatch):
    monkeypatch.setattr(fleet_tray, "TLS_ENABLED", True)
    assert fleet_tray._scheme() == "https"
    monkeypatch.setattr(fleet_tray, "TLS_ENABLED", False)
    assert fleet_tray._scheme() == "http"


def test_start_backend_refuses_when_tls_cert_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(fleet_tray, "TLS_ENABLED", True)
    monkeypatch.setattr(fleet_tray, "CERT_FILE", tmp_path / "missing.crt")
    monkeypatch.setattr(fleet_tray, "KEY_FILE", tmp_path / "missing.key")

    with mock.patch.object(fleet_tray, "health_ok", return_value=False), \
         mock.patch.object(fleet_tray.subprocess, "Popen") as popen:
        assert fleet_tray.start_backend() is False
        popen.assert_not_called()
