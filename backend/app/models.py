from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.config import DEFAULT_PASSWORD_LOCK_MESSAGE

ShellName = Literal["powershell", "cmd"]
AuthType = Literal["password", "key"]
HostKeyPolicy = Literal["pin", "strict", "accept"]
BlockLockMode = Literal["full", "password"]


class HostInput(BaseModel):
    display_name: str
    notes: str = ""
    host: str
    port: int = 22
    username: str
    auth_type: AuthType = "password"
    password: Optional[str] = None
    key_path: Optional[str] = None
    key_passphrase: Optional[str] = None
    shell: ShellName = "powershell"
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True


class HostUpdate(BaseModel):
    display_name: Optional[str] = None
    notes: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    username: Optional[str] = None
    auth_type: Optional[AuthType] = None
    password: Optional[str] = None
    key_path: Optional[str] = None
    key_passphrase: Optional[str] = None
    shell: Optional[ShellName] = None
    tags: Optional[list[str]] = None
    enabled: Optional[bool] = None


class TestHostInput(BaseModel):
    host: str
    port: int = 22
    username: str
    auth_type: AuthType = "password"
    password: Optional[str] = None
    key_path: Optional[str] = None
    key_passphrase: Optional[str] = None


class ScreenInput(BaseModel):
    enabled: bool = True
    port: int = Field(default=5900, ge=1, le=65535)
    view_only_password: Optional[str] = None


class QuickCommandModel(BaseModel):
    id: str
    label: str
    script: str
    shell: Literal["powershell", "cmd", "inherit"] = "inherit"
    pinned: bool = False
    placeholder: Optional[str] = None
    danger: bool = False


class SettingsModel(BaseModel):
    default_key_path: str = ""
    default_timeout_seconds: int = 120
    default_concurrency: int = 8
    max_concurrency: int = 32
    default_shell: ShellName = "powershell"
    exec_flags: str = "-NoProfile -ExecutionPolicy Bypass"
    host_key_policy: HostKeyPolicy = "pin"
    health_interval_seconds: int = 15
    blocks_auto_retry: bool = True
    blocks_auto_retry_debounce_seconds: int = 20
    blocks_auto_retry_cooldown_seconds: int = 600
    theme_mode: Literal["dark", "light", "system"] = "dark"
    theme_palette: str = "default"
    theme_accent: str = ""
    password_lock_message: str = DEFAULT_PASSWORD_LOCK_MESSAGE
    quick_commands: Optional[list[QuickCommandModel]] = None


class ExecRequest(BaseModel):
    host_ids: list[str]
    script: str
    shell: Literal["powershell", "cmd", "inherit"] = "inherit"
    mode: Literal["parallel", "sequential"] = "parallel"
    concurrency: Optional[int] = None
    timeout_seconds: Optional[int] = None
    retries: int = 0
    serialize_hosts: bool = False


class BlockDomainInput(BaseModel):
    domain: str
    host_ids: Optional[list[str]] = None
    lock_mode: BlockLockMode = "full"


class BlockRetryInput(BaseModel):
    host_ids: Optional[list[str]] = None


class UnlockPasswordInput(BaseModel):
    current_password: Optional[str] = None
    new_password: str = Field(min_length=1, max_length=128)


class ProxyVerifyInput(BaseModel):
    domain: str
    client_ip: str
    password: str = Field(max_length=128)


class ProxyRolloutInput(BaseModel):
    host_ids: Optional[list[str]] = None
    remove: bool = False


class RunNode(BaseModel):
    host_id: str
    host_name: str
    status: Literal[
        "pending", "connecting", "running", "success", "failed", "timeout", "unreachable", "canceled"
    ] = "pending"
    exit_code: Optional[int] = None
    duration_ms: Optional[int] = None
    error: Optional[str] = None
    started_at: Optional[str] = None
    ended_at: Optional[str] = None


class RunOut(BaseModel):
    id: str
    created_at: str
    script: str
    shell: str
    mode: str
    concurrency: int
    timeout_seconds: int
    retries: int
    host_ids: list[str]
    status: Literal["running", "success", "failed", "partial", "canceled"] = "running"
    nodes: list[RunNode] = Field(default_factory=list)
    finished_at: Optional[str] = None


class LoginInput(BaseModel):
    username: str
    password: str


class ImportPayload(BaseModel):
    version: int = 1
    settings: Optional[dict] = None
    hosts: list[dict] = Field(default_factory=list)
    secrets: Optional[dict] = None
