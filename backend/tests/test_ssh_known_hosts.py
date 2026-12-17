import pytest

from app.secrets_store import SecretsStore
from app.services.ssh import SSHService


class FakeKey:
    def export_public_key(self) -> bytes:
        return b"ssh-ed25519 AAAAC3Nza test"


class FakeConnection:
    def get_server_host_key(self) -> FakeKey:
        return FakeKey()


def make_service(tmp_path) -> SSHService:
    secrets = SecretsStore(tmp_path / "secrets.enc.json", "test-master-key")
    return SSHService(secrets, tmp_path / "known_hosts", lambda: {})


def test_remember_host_key_writes_text_not_bytes_repr(tmp_path):
    service = make_service(tmp_path)
    service._remember_host_key("192.0.2.113", 22, FakeConnection())
    text = (tmp_path / "known_hosts").read_text("utf-8")
    assert "b'" not in text
    assert text.strip() == "192.0.2.113 ssh-ed25519 AAAAC3Nza test"


def test_remember_host_key_brackets_custom_port(tmp_path):
    service = make_service(tmp_path)
    service._remember_host_key("192.0.2.113", 2222, FakeConnection())
    text = (tmp_path / "known_hosts").read_text("utf-8")
    assert text.strip() == "[192.0.2.113]:2222 ssh-ed25519 AAAAC3Nza test"


def test_repair_known_hosts_cleans_bytes_repr(tmp_path):
    path = tmp_path / "known_hosts"
    path.write_text("192.0.2.113 b'ssh-rsa AAAAB3Nza'\n", "utf-8")
    make_service(tmp_path)
    text = path.read_text("utf-8")
    assert "b'" not in text
    assert text.strip() == "192.0.2.113 ssh-rsa AAAAB3Nza"


class FakeSFTPFile:
    def __init__(self, captured: dict) -> None:
        self.captured = captured

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def write(self, data) -> None:
        self.captured["data"] = data


class FakeSFTPClient:
    def __init__(self, captured: dict) -> None:
        self.captured = captured

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def open(self, path, mode):
        self.captured["path"] = path
        self.captured["mode"] = mode
        return FakeSFTPFile(self.captured)


class FakeUploadConnection:
    def __init__(self, captured: dict) -> None:
        self.captured = captured

    def start_sftp_client(self):
        return FakeSFTPClient(self.captured)


@pytest.mark.asyncio
async def test_upload_uses_binary_mode_and_utf8_bom(tmp_path):
    captured: dict = {}
    service = make_service(tmp_path)
    await service._upload(FakeUploadConnection(captured), "C:\\Windows\\Temp\\x.ps1", "Write-Host hi", "powershell")
    assert captured["mode"] == "wb"
    assert captured["data"].startswith(b"\xef\xbb\xbf")
    assert b"Write-Host hi" in captured["data"]
