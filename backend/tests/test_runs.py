from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api import runs
from app.main import app
from app.security import require_user
from app.store.runs import RunsStore


def make_run(run_id):
    return {
        "id": run_id,
        "created_at": f"2026-01-01T00:00:0{run_id}Z",
        "status": "success",
        "nodes": [],
    }


def test_clear_all(tmp_path):
    store = RunsStore(tmp_path)
    store.save(make_run("1"))
    store.save(make_run("2"))

    assert store.clear() == 2
    assert store.list() == []


def test_clear_skips_ids(tmp_path):
    store = RunsStore(tmp_path)
    store.save(make_run("1"))
    store.save(make_run("2"))

    assert store.clear(skip_ids={"2"}) == 1
    assert store.get("1") is None
    assert store.get("2") is not None


def test_clear_runs_endpoint(monkeypatch):
    calls = []

    async def clear_history():
        calls.append(True)
        return 3

    monkeypatch.setattr(runs.ctx, "executor", SimpleNamespace(clear_history=clear_history))
    app.dependency_overrides[require_user] = lambda: "admin"
    try:
        with TestClient(app) as client:
            response = client.delete("/api/runs")
    finally:
        app.dependency_overrides.pop(require_user, None)

    assert response.status_code == 200
    assert response.json() == {"deleted": 3}
    assert calls == [True]
