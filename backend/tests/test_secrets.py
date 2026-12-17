from app.secrets_store import SecretsStore


def test_secret_roundtrip(tmp_path):
    store = SecretsStore(tmp_path / "secrets.json", "master-key")
    store.set("host1:password", "s3cr3t!")
    assert store.get("host1:password") == "s3cr3t!"
    assert store.has("host1:password")


def test_secret_persisted_encrypted(tmp_path):
    path = tmp_path / "secrets.json"
    store = SecretsStore(path, "master-key")
    store.set("a", "plaintext-value")
    raw = path.read_text("utf-8")
    assert "plaintext-value" not in raw


def test_delete_prefix(tmp_path):
    store = SecretsStore(tmp_path / "secrets.json", "k")
    store.set("h1:password", "x")
    store.set("h1:passphrase", "y")
    store.set("h2:password", "z")
    store.delete_prefix("h1:")
    assert not store.has("h1:password")
    assert not store.has("h1:passphrase")
    assert store.has("h2:password")


def test_wrong_master_key_cannot_decrypt(tmp_path):
    path = tmp_path / "secrets.json"
    SecretsStore(path, "key-one").set("x", "value")
    assert SecretsStore(path, "key-two").get("x") is None
