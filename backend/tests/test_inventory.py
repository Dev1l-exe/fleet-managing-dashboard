from app.config import DEFAULT_PASSWORD_LOCK_MESSAGE
from app.models import SettingsModel
from app.store.inventory import InventoryStore


def make_store(tmp_path):
    return InventoryStore(tmp_path / "hosts.json", {"default_shell": "powershell"})


def record(host_id="h1"):
    return {
        "id": host_id,
        "display_name": "Host 1",
        "host": "10.0.0.1",
        "port": 22,
        "username": "admin",
        "auth": {"type": "password", "secret_ref": f"{host_id}:password"},
        "shell": "powershell",
        "tags": [],
        "enabled": True,
    }


async def test_add_get_update_delete(tmp_path):
    store = make_store(tmp_path)
    await store.add_host(record())
    assert store.get("h1")["host"] == "10.0.0.1"

    updated = await store.update_host("h1", {"display_name": "Renamed"})
    assert updated["display_name"] == "Renamed"

    assert await store.delete_host("h1") is True
    assert store.get("h1") is None


async def test_persists_across_instances(tmp_path):
    path = tmp_path / "hosts.json"
    store = InventoryStore(path, {})
    await store.add_host(record())
    reloaded = InventoryStore(path, {})
    assert len(reloaded.hosts()) == 1
    assert reloaded.get("h1")["host"] == "10.0.0.1"


async def test_settings_update(tmp_path):
    store = make_store(tmp_path)
    settings = await store.update_settings({"default_concurrency": 4})
    assert settings["default_concurrency"] == 4
    assert store.settings()["default_concurrency"] == 4


async def test_set_status_in_memory(tmp_path):
    store = make_store(tmp_path)
    await store.add_host(record())
    await store.set_status("h1", "online")
    assert store.get("h1")["last_status"] == "online"


def test_settings_model_quick_commands():
    body = SettingsModel(
        quick_commands=[
            {
                "id": "qc1",
                "label": "Popup",
                "script": "msg * hi",
                "shell": "powershell",
                "pinned": True,
            }
        ]
    )
    dumped = body.model_dump()
    assert dumped["quick_commands"][0]["label"] == "Popup"
    assert dumped["quick_commands"][0]["pinned"] is True


async def test_quick_commands_roundtrip(tmp_path):
    store = make_store(tmp_path)
    commands = [
        {
            "id": "qc1",
            "label": "Popup",
            "script": "msg * hi",
            "shell": "powershell",
            "pinned": True,
        }
    ]
    settings = await store.update_settings({"quick_commands": commands})
    assert settings["quick_commands"] == commands

    reloaded = InventoryStore(tmp_path / "hosts.json", {"default_shell": "powershell"})
    assert reloaded.settings()["quick_commands"] == commands


def test_settings_model_password_lock_message_defaults_and_overrides():
    assert SettingsModel().password_lock_message == DEFAULT_PASSWORD_LOCK_MESSAGE

    custom = SettingsModel(password_lock_message="Custom approval note")
    assert custom.password_lock_message == "Custom approval note"


async def test_quick_commands_none_preserves_existing(tmp_path):
    store = make_store(tmp_path)
    commands = [{"id": "qc1", "label": "Popup", "script": "msg * hi"}]
    await store.update_settings({"quick_commands": commands})
    await store.update_settings({"quick_commands": None})
    assert store.settings()["quick_commands"] == commands
