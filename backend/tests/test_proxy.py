"""Password-lock proxy grants, rate limiting and PAC generation."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import time
from pathlib import Path
from types import SimpleNamespace

from argon2 import PasswordHasher

from app.config import DEFAULT_PASSWORD_LOCK_MESSAGE
from app.services.proxy import ProxyService, UNLOCK_SECRET_KEY


class FakeStore:
    def __init__(self, blocks):
        self._blocks = copy.deepcopy(blocks)

    def list(self):
        return copy.deepcopy(self._blocks)


class FakeSecrets:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value


def make_service(tmp_path: Path, blocks, values=None, settings_provider=None) -> ProxyService:
    config = SimpleNamespace(
        proxy_dir=tmp_path / "proxy",
        proxy_confdir=tmp_path / "proxy" / "confdir",
        proxy_ca_cert_path=tmp_path / "proxy" / "fleet-ca.crt",
        proxy_api_token_path=tmp_path / "proxy" / "api-token",
        proxy_log_path=tmp_path / "proxy" / "proxy.log",
        proxy_audit_path=tmp_path / "proxy" / "audit.jsonl",
        proxy_ca_name="Test Fleet CA",
        proxy_public_host="192.0.2.10",
        proxy_port=8081,
        proxy_pac_port=8082,
        proxy_grant_hours=12,
        proxy_enabled=True,
        proxy_allowed_networks="192.0.2.0/24",
    )
    service = ProxyService(
        config, FakeStore(blocks), FakeSecrets(values), settings_provider
    )
    service._ready = True
    service.api_token = "test-proxy-token"
    return service


def password_block():
    return {
        "id": "blk",
        "domain": "poki.com",
        "names": ["poki.com", "www.poki.com"],
        "action": "add",
        "lock_mode": "password",
        "state": "active",
        "hosts": {},
    }


def test_verify_unlock_returns_signed_grant(tmp_path):
    service = make_service(
        tmp_path,
        [password_block()],
        {UNLOCK_SECRET_KEY: PasswordHasher().hash("correct horse")},
    )

    before = int(time.time())
    result = service.verify_unlock("www.poki.com", "192.0.2.22", "correct horse")

    assert result["ok"] is True
    assert result["domain"] == "poki.com"
    assert result["expires_at"] >= before + 12 * 3600

    padded = result["token"] + "=" * (-len(result["token"]) % 4)
    decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    apex, expires, signature = decoded.rsplit("|", 2)
    assert apex == "poki.com"
    assert int(expires) == result["expires_at"]
    expected = hmac.new(
        b"test-proxy-token",
        f"{apex}|{expires}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert signature == expected


def test_verify_unlock_rejects_wrong_password_and_unknown_domain(tmp_path):
    service = make_service(
        tmp_path,
        [password_block()],
        {UNLOCK_SECRET_KEY: PasswordHasher().hash("correct horse")},
    )

    wrong = service.verify_unlock("poki.com", "192.0.2.22", "nope")
    unknown = service.verify_unlock("example.com", "192.0.2.22", "correct horse")

    assert wrong == {"ok": False, "error": "Incorrect password"}
    assert unknown == {"ok": False, "error": "This domain is not password-locked"}


def test_verify_unlock_rate_limits_failed_attempts(tmp_path):
    service = make_service(
        tmp_path,
        [password_block()],
        {UNLOCK_SECRET_KEY: PasswordHasher().hash("correct horse")},
    )

    for _ in range(5):
        assert service.verify_unlock("poki.com", "192.0.2.22", "nope")["ok"] is False

    blocked = service.verify_unlock("poki.com", "192.0.2.22", "correct horse")
    assert blocked["ok"] is False
    assert "Too many attempts" in blocked["error"]


def test_pac_and_domain_payload_only_include_password_blocks(tmp_path):
    full_block = {
        "id": "full",
        "domain": "example.com",
        "names": ["example.com", "www.example.com"],
        "action": "add",
        "lock_mode": "full",
        "state": "active",
        "hosts": {},
    }
    service = make_service(tmp_path, [password_block(), full_block])

    pac = service.build_pac()
    payload = service.state_payload()

    assert 'PROXY 192.0.2.10:8081; DIRECT' in pac
    assert '"poki.com"' in pac
    assert '"www.poki.com"' in pac
    assert "example.com" not in pac
    assert payload["domains"] == [
        {"domain": "poki.com", "names": ["poki.com", "www.poki.com"]}
    ]


def test_state_payload_exposes_editable_password_page_message(tmp_path):
    settings = {"password_lock_message": "Ask a teacher to unlock this site."}
    service = make_service(
        tmp_path,
        [password_block()],
        settings_provider=lambda: settings,
    )

    assert service.state_payload()["message"] == "Ask a teacher to unlock this site."

    settings["password_lock_message"] = "Updated message from Settings."
    assert service.state_payload()["message"] == "Updated message from Settings."


def test_state_payload_falls_back_to_default_message(tmp_path):
    service = make_service(tmp_path, [password_block()])
    assert service.state_payload()["message"] == DEFAULT_PASSWORD_LOCK_MESSAGE

    blank = make_service(
        tmp_path,
        [password_block()],
        settings_provider=lambda: {"password_lock_message": "   "},
    )
    assert blank.state_payload()["message"] == DEFAULT_PASSWORD_LOCK_MESSAGE


def test_short_unlock_password_is_allowed(tmp_path):
    service = make_service(tmp_path, [password_block()])

    service.set_unlock_password(None, "abc")
    assert service.verify_unlock("poki.com", "192.0.2.22", "abc")["ok"] is True

    try:
        service.set_unlock_password("abc", "")
    except ValueError as exc:
        assert "Enter an unlock password" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("empty unlock password should fail")


def test_station_policy_ends_browser_session_on_close(tmp_path):
    service = make_service(tmp_path, [password_block()])
    cert_path = tmp_path / "proxy" / "fleet-ca.crt"
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    cert_path.write_bytes(b"test-ca")
    service.ca_thumbprint = "TESTTHUMB"

    setup = service.build_setup_script()

    assert "Set-ItemProperty -Path $chrome -Name RestoreOnStartup -Value 5" in setup
    assert "Set-ItemProperty -Path $chrome -Name BackgroundModeEnabled -Value 0" in setup
    assert "Set-ItemProperty -Path $edge -Name RestoreOnStartup -Value 5" in setup
    assert "Set-ItemProperty -Path $edge -Name BackgroundModeEnabled -Value 0" in setup
    assert "Set-ItemProperty -Path $edge -Name StartupBoostEnabled -Value 0" in setup
    assert "'browser.startup.page' = @{ Value = 1; Status = 'locked' }" in setup
    assert "'browser.sessionstore.resume_from_crash' = @{ Value = $false; Status = 'locked' }" in setup

    uninstall = service.build_uninstall_script()
    for name in (
        "RestoreOnStartup",
        "BackgroundModeEnabled",
        "StartupBoostEnabled",
    ):
        assert f"'{name}'" in uninstall


def test_unlock_password_can_be_set_and_changed(tmp_path):
    service = make_service(tmp_path, [password_block()])

    service.set_unlock_password(None, "first password")
    assert service.has_unlock_password() is True
    assert service.secrets.get(UNLOCK_SECRET_KEY) != "first password"

    try:
        service.set_unlock_password("wrong", "second password")
    except ValueError as exc:
        assert "incorrect" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("wrong current password should fail")

    service.set_unlock_password("first password", "second password")
    assert service.verify_unlock("poki.com", "192.0.2.22", "second password")["ok"] is True

