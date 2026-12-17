import type {
  BlockListResponse,
  BlockLockMode,
  BlockRetryAllResult,
  ClientInfo,
  DomainBlock,
  DomainValidation,
  ExecRequest,
  Host,
  HostInput,
  InventoryExport,
  ProxyAuditEvent,
  ProxyStatus,
  Run,
  ScreenStatus,
  Settings,
  TestHostInput,
  TestResult,
  ThisPcInfo,
  UnlockPasswordStatus,
} from "../types";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...((options.headers as Record<string, string>) || {}),
  };
  const res = await fetch(`/api${path}`, {
    credentials: "include",
    ...options,
    headers,
  });
  const text = await res.text();
  let data: any = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" && "detail" in data ? data.detail : data;
    throw new ApiError(res.status, typeof detail === "string" ? detail : res.statusText);
  }
  return data as T;
}

export const api = {
  me: () => request<{ user: string }>("/auth/me"),
  login: (username: string, password: string) =>
    request<{ user: string }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  logout: () => request<{ ok: boolean }>("/auth/logout", { method: "POST" }),

  listHosts: () => request<Host[]>("/hosts"),
  createHost: (input: HostInput) =>
    request<Host>("/hosts", { method: "POST", body: JSON.stringify(input) }),
  updateHost: (id: string, input: Partial<HostInput>) =>
    request<Host>(`/hosts/${id}`, { method: "PUT", body: JSON.stringify(input) }),
  deleteHost: (id: string) => request<{ ok: boolean }>(`/hosts/${id}`, { method: "DELETE" }),
  testHost: (id: string) => request<TestResult>(`/hosts/${id}/test`, { method: "POST" }),
  testAdhoc: (input: TestHostInput) =>
    request<TestResult>("/hosts/test", { method: "POST", body: JSON.stringify(input) }),

  getScreen: (id: string) => request<ScreenStatus>(`/hosts/${id}/screen`),
  updateScreen: (id: string, body: { enabled: boolean; port?: number; view_only_password?: string }) =>
    request<ScreenStatus>(`/hosts/${id}/screen`, { method: "PUT", body: JSON.stringify(body) }),

  clientInfo: () => request<ClientInfo>("/onboarding/client-info"),
  thisPc: () => request<ThisPcInfo>("/onboarding/this-pc"),

  getSettings: () => request<Settings>("/settings"),
  updateSettings: (settings: Settings) =>
    request<Settings>("/settings", { method: "PUT", body: JSON.stringify(settings) }),

  exportInventory: (includeSecrets: boolean) =>
    request<InventoryExport>(`/inventory/export?include_secrets=${includeSecrets ? "true" : "false"}`),
  importInventory: (payload: InventoryExport, merge: boolean) =>
    request<{ ok: boolean; count: number }>(`/inventory/import?merge=${merge ? "true" : "false"}`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  validateDomain: (domain: string) =>
    request<DomainValidation>("/blocks/validate", {
      method: "POST",
      body: JSON.stringify({ domain }),
    }),
  listBlocks: () => request<BlockListResponse>("/blocks"),
  addBlock: (domain: string, hostIds?: string[], lockMode: BlockLockMode = "full") =>
    request<DomainBlock>("/blocks", {
      method: "POST",
      body: JSON.stringify({ domain, host_ids: hostIds ?? null, lock_mode: lockMode }),
    }),
  retryBlock: (id: string, hostIds?: string[]) =>
    request<DomainBlock>(`/blocks/${id}/retry`, {
      method: "POST",
      body: JSON.stringify({ host_ids: hostIds ?? null }),
    }),
  retryAllBlocks: () => request<BlockRetryAllResult>("/blocks/retry-all", { method: "POST" }),
  removeBlock: (id: string) => request<DomainBlock>(`/blocks/${id}`, { method: "DELETE" }),

  getProxyStatus: () => request<ProxyStatus>("/proxy/status"),
  getProxySetupScript: () => request<string>("/proxy/setup-script"),
  getProxyUninstallScript: () => request<string>("/proxy/uninstall-script"),
  rolloutProxy: (body: { host_ids?: string[] | null; remove?: boolean }) =>
    request<Run>("/proxy/rollout", { method: "POST", body: JSON.stringify(body) }),
  getUnlockPasswordStatus: () => request<UnlockPasswordStatus>("/proxy/unlock-password"),
  setUnlockPassword: (currentPassword: string | null, newPassword: string) =>
    request<UnlockPasswordStatus>("/proxy/unlock-password", {
      method: "PUT",
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    }),
  getProxyAudit: (limit = 20) =>
    request<{ events: ProxyAuditEvent[] }>(`/proxy/audit?limit=${limit}`),

  startExec: (req: ExecRequest) =>
    request<Run>("/exec", { method: "POST", body: JSON.stringify(req) }),
  listRuns: () => request<Run[]>("/runs"),
  clearRuns: () => request<{ deleted: number }>("/runs", { method: "DELETE" }),
  getRun: (id: string) => request<Run>(`/runs/${id}`),
  cancelRun: (id: string) => request<Run>(`/runs/${id}/cancel`, { method: "POST" }),
};
