from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BASE_DIR / "data"

DEFAULT_PASSWORD_LOCK_MESSAGE = (
    "This station is using the Fleet approval proxy. Enter the unlock password to "
    "continue to this site."
)


class AppConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_host: str = "127.0.0.1"
    app_port: int = 8080

    # TLS termination for the dashboard itself. When enabled, the session
    # cookie is marked Secure, so plain HTTP can no longer authenticate.
    tls_enabled: bool = False
    tls_certfile: Optional[Path] = None
    tls_keyfile: Optional[Path] = None
    tls_cafile: Optional[Path] = None

    master_key: str = "change-me-master-key"
    session_secret: str = "change-me-session-secret"

    admin_username: str = "admin"
    admin_password: str = "change-me"
    admin_password_hash: str = ""

    data_dir: Path = DEFAULT_DATA_DIR

    default_timeout_seconds: int = 120
    default_concurrency: int = 8
    max_concurrency: int = 32
    health_interval_seconds: int = 15
    default_shell: str = "powershell"
    exec_flags: str = "-NoProfile -ExecutionPolicy Bypass"
    host_key_policy: str = "pin"

    # Password-lock filtering proxy. The proxy only intercepts the domains
    # listed as password blocks; everything else is routed DIRECT by the PAC.
    proxy_enabled: bool = True
    proxy_port: int = 8081
    proxy_pac_port: int = 8082
    # Documentation-range placeholders: set these in .env for your network.
    proxy_public_host: str = "192.0.2.10"
    proxy_api_base: str = "https://127.0.0.1:8080"
    proxy_allowed_networks: str = "192.0.2.0/24"
    proxy_grant_hours: int = 12
    proxy_ca_name: str = "Fleet Dashboard Proxy CA"

    @property
    def inventory_path(self) -> Path:
        return self.data_dir / "hosts.json"

    @property
    def secrets_path(self) -> Path:
        return self.data_dir / "secrets.enc.json"

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"

    @property
    def known_hosts_path(self) -> Path:
        return self.data_dir / "known_hosts"

    @property
    def proxy_dir(self) -> Path:
        return self.data_dir / "proxy"

    @property
    def proxy_confdir(self) -> Path:
        return self.proxy_dir / "confdir"

    @property
    def proxy_ca_cert_path(self) -> Path:
        return self.proxy_dir / "fleet-ca.crt"

    @property
    def proxy_ca_key_path(self) -> Path:
        return self.proxy_dir / "fleet-ca.key"

    @property
    def proxy_api_token_path(self) -> Path:
        return self.proxy_dir / "api-token"

    @property
    def proxy_log_path(self) -> Path:
        return self.proxy_dir / "proxy.log"

    @property
    def proxy_audit_path(self) -> Path:
        return self.proxy_dir / "audit.jsonl"

    @property
    def tls_dir(self) -> Path:
        return self.data_dir / "tls"

    @property
    def tls_cert_path(self) -> Path:
        return self.tls_certfile or (self.tls_dir / "fleet-server.crt")

    @property
    def tls_key_path(self) -> Path:
        return self.tls_keyfile or (self.tls_dir / "fleet-server.key")

    @property
    def tls_ca_path(self) -> Path:
        return self.tls_cafile or (self.tls_dir / "fleet-ca.crt")

    def default_settings(self) -> dict:
        return {
            "default_key_path": "",
            "default_timeout_seconds": self.default_timeout_seconds,
            "default_concurrency": self.default_concurrency,
            "max_concurrency": self.max_concurrency,
            "default_shell": self.default_shell,
            "exec_flags": self.exec_flags,
            "host_key_policy": self.host_key_policy,
            "health_interval_seconds": self.health_interval_seconds,
            "blocks_auto_retry": True,
            "blocks_auto_retry_debounce_seconds": 20,
            "blocks_auto_retry_cooldown_seconds": 600,
            "theme_mode": "dark",
            "theme_palette": "default",
            "theme_accent": "",
            "password_lock_message": DEFAULT_PASSWORD_LOCK_MESSAGE,
        }


def load_config() -> AppConfig:
    return AppConfig()
