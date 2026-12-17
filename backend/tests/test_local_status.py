from fastapi.testclient import TestClient

from app import main as main_module


class FakeInventory:
    def hosts(self):
        return [
            {"id": "1", "enabled": True, "last_status": "online"},
            {"id": "2", "enabled": True, "last_status": "offline"},
            {"id": "3", "enabled": True, "last_status": "busy"},
            {"id": "4", "enabled": False, "last_status": "online"},
        ]


def test_local_status_rejects_remote_clients():
    client = TestClient(main_module.app)
    try:
        response = client.get("/api/local/status")
    finally:
        client.close()
    assert response.status_code == 403


def test_local_status_counts_loopback(monkeypatch):
    monkeypatch.setattr(main_module.ctx, "inventory", FakeInventory())
    client = TestClient(main_module.app, client=("127.0.0.1", 50000))
    try:
        response = client.get("/api/local/status")
    finally:
        client.close()
    assert response.status_code == 200
    assert response.json() == {"online": 2, "offline": 1, "total": 3}
