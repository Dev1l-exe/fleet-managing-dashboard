from __future__ import annotations

from app.config import load_config
from app.secrets_store import SecretsStore
from app.services.blocks import BlockService
from app.services.executor import ExecutionManager
from app.services.health import HealthMonitor
from app.services.proxy import ProxyService
from app.services.screen import ScreenManager
from app.services.ssh import SSHService
from app.store.blocks import BlockStore
from app.store.inventory import InventoryStore
from app.store.runs import RunsStore
from app.ws.hub import ConnectionManager


class AppContext:
    """Process-wide singletons wiring config, storage and services together."""

    def __init__(self) -> None:
        self.config = load_config()
        cfg = self.config
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        cfg.runs_dir.mkdir(parents=True, exist_ok=True)

        self.inventory = InventoryStore(cfg.inventory_path, cfg.default_settings())
        self.secrets = SecretsStore(cfg.secrets_path, cfg.master_key)
        self.runs = RunsStore(cfg.runs_dir)
        self.hub = ConnectionManager()
        self.ssh = SSHService(self.secrets, cfg.known_hosts_path, self.inventory.settings)
        self.screen = ScreenManager(self.ssh, self.inventory, self.secrets)
        self.executor = ExecutionManager(self.ssh, self.inventory, self.runs, self.hub, cfg)
        self.block_store = BlockStore(cfg.data_dir / "domain-blocks.json")
        self.blocks = BlockService(self.inventory, self.executor, self.block_store)
        self.proxy = ProxyService(
            cfg, self.block_store, self.secrets, self.inventory.settings
        )
        self.health = HealthMonitor(self.inventory, self.hub, cfg.health_interval_seconds)
        self.health.on_online = self.blocks.note_host_online


ctx = AppContext()
