export type ShellName = "powershell" | "cmd";
export type ExecShell = ShellName | "inherit";
export type AuthType = "password" | "key";
export type ExecMode = "parallel" | "sequential";

export interface HostScreen {
  enabled: boolean;
  port: number;
  has_password: boolean;
}

export interface ScreenStats {
  host_id: string;
  duration_seconds: number;
  down_bytes: number;
  up_bytes: number;
  down_bps: number;
  up_bps: number;
}

export interface ScreenStatus extends HostScreen {
  active: ScreenStats | null;
}

export interface Host {
  id: string;
  display_name: string;
  notes: string;
  host: string;
  port: number;
  username: string;
  auth_type: AuthType;
  key_path?: string | null;
  shell: ShellName;
  tags: string[];
  enabled: boolean;
  has_password: boolean;
  has_passphrase: boolean;
  screen?: HostScreen | null;
  last_status: string;
  last_seen_at?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface HostInput {
  display_name: string;
  notes: string;
  host: string;
  port: number;
  username: string;
  auth_type: AuthType;
  password?: string | null;
  key_path?: string | null;
  key_passphrase?: string | null;
  shell: ShellName;
  tags: string[];
  enabled: boolean;
}

export interface TestHostInput {
  host: string;
  port: number;
  username: string;
  auth_type: AuthType;
  password?: string | null;
  key_path?: string | null;
  key_passphrase?: string | null;
}

export interface QuickCommand {
  id: string;
  label: string;
  script: string;
  shell: ExecShell;
  pinned: boolean;
  placeholder?: string | null;
  danger?: boolean;
}

export interface Settings {
  default_key_path: string;
  default_timeout_seconds: number;
  default_concurrency: number;
  max_concurrency: number;
  default_shell: ShellName;
  exec_flags: string;
  host_key_policy: "pin" | "strict" | "accept";
  health_interval_seconds: number;
  blocks_auto_retry: boolean;
  blocks_auto_retry_debounce_seconds: number;
  blocks_auto_retry_cooldown_seconds: number;
  theme_mode: "dark" | "light" | "system";
  theme_palette: string;
  theme_accent: string;
  password_lock_message: string;
  quick_commands?: QuickCommand[] | null;
}

export interface ClientInfo {
  client_ip: string;
  server_ip: string;
  server_hostname: string;
  is_local: boolean;
  bootstrap_url: string;
  ssh_port: number;
}

export interface ThisPcInfo extends ClientInfo {
  existing_host: Host | null;
}

export interface TestResult {
  ok: boolean;
  error?: string;
  kind?: string;
  user?: string;
  hostname?: string;
  os?: string;
  version?: string;
  powershell?: string;
  is_admin?: boolean;
}

export type NodeStatus =
  | "pending"
  | "connecting"
  | "running"
  | "success"
  | "failed"
  | "timeout"
  | "unreachable"
  | "canceled";

export interface RunNode {
  host_id: string;
  host_name: string;
  status: NodeStatus;
  exit_code?: number | null;
  duration_ms?: number | null;
  error?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
}

export type RunStatus = "running" | "success" | "failed" | "partial" | "canceled";

export interface Run {
  id: string;
  created_at: string;
  script: string;
  shell: string;
  mode: string;
  concurrency: number;
  timeout_seconds: number;
  retries: number;
  host_ids: string[];
  status: RunStatus;
  nodes: RunNode[];
  finished_at?: string | null;
}

export interface ExecRequest {
  host_ids: string[];
  script: string;
  shell: ExecShell;
  mode: ExecMode;
  concurrency?: number | null;
  timeout_seconds?: number | null;
  retries: number;
}

export interface InventoryExport {
  version: number;
  settings?: Settings;
  hosts: Host[] | Record<string, unknown>[];
  secrets?: Record<string, string>;
}

export interface NodeOutput {
  text: string;
}

export type BlockState = "applying" | "active" | "partial" | "removing" | "remove_partial";
export type BlockLockMode = "full" | "password";

export interface BlockHostStatus {
  host_name: string;
  status: NodeStatus;
  error?: string | null;
}

export interface DomainBlock {
  id: string;
  domain: string;
  names: string[];
  action: "add" | "remove";
  lock_mode?: BlockLockMode;
  state: BlockState;
  created_at: string;
  updated_at: string;
  created_by: string;
  last_run_id: string | null;
  hosts: Record<string, BlockHostStatus>;
}

export interface DomainValidation {
  domain: string;
  names: string[];
  resolved: string[];
}

export interface BlockListResponse {
  backend: string;
  blocks: DomainBlock[];
}

export interface BlockRetryAllResult {
  launched: { id: string; domain: string; hosts: number }[];
  skipped: { domain: string; reason: string }[];
  total_hosts: number;
}

export interface ProxyStatus {
  enabled: boolean;
  running: boolean;
  healthy: boolean;
  port: number;
  proxy_url: string;
  pac_url: string;
  pac_running: boolean;
  ca_ready: boolean;
  ca_thumbprint: string;
  ca_download_url: string;
  domains: number;
  has_unlock_password: boolean;
  grant_hours: number;
  allowed_networks: string[];
  error: string | null;
}

export interface ProxyAuditEvent {
  ts: string;
  event: string;
  domain?: string;
  client_ip?: string;
  expires_at?: number;
  user?: string;
  remove?: boolean;
  hosts?: number;
  run_id?: string;
}

export interface UnlockPasswordStatus {
  configured: boolean;
}

export interface BlockCompletionSummary {
  total: number;
  success: number;
  failed: number;
  offline: number;
  failed_hosts: string[];
}

export interface BlockCompletion {
  id: string;
  run_id?: string;
  reason: "manual" | "auto";
  block: {
    id: string;
    domain: string;
    action: "add" | "remove";
    lock_mode?: BlockLockMode;
    state: BlockState | "removed";
  };
  summary: BlockCompletionSummary;
  created_at: number;
}

export interface WsEvent {
  type: string;
  run_id?: string;
  host_id?: string;
  status?: string;
  data?: string;
  node?: RunNode;
  run?: Run;
  block?: BlockCompletion["block"];
  summary?: BlockCompletionSummary;
  reason?: "manual" | "auto";
}
