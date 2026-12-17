import { useEffect, useRef, useState } from "react";
import clsx from "clsx";

import { api } from "../api/client";
import { Alert, Button, Field, Input, PageHeader, Panel, SegmentedControl, Select, inputClass } from "../components/ui";
import { useFleetStore } from "../store/useFleetStore";
import type {
  InventoryExport,
  ProxyAuditEvent,
  ProxyStatus,
  Settings as SettingsType,
} from "../types";
import { PALETTES, applyTheme, normalizeHex, normalizePalette } from "../utils/theme";

export function Settings() {
  const settings = useFleetStore((state) => state.settings);
  const saveSettings = useFleetStore((state) => state.saveSettings);
  const exportInventory = useFleetStore((state) => state.exportInventory);
  const importInventory = useFleetStore((state) => state.importInventory);
  const hosts = useFleetStore((state) => state.hosts);
  const setCurrentRun = useFleetStore((state) => state.setCurrentRun);
  const openConsole = useFleetStore((state) => state.openConsole);

  const [draft, setDraft] = useState<SettingsType | null>(settings);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [includeSecrets, setIncludeSecrets] = useState(false);
  const [mergeImport, setMergeImport] = useState(true);
  const [proxy, setProxy] = useState<ProxyStatus | null>(null);
  const [proxyError, setProxyError] = useState<string | null>(null);
  const [proxyNotice, setProxyNotice] = useState<string | null>(null);
  const [proxyBusy, setProxyBusy] = useState(false);
  const [rolloutHost, setRolloutHost] = useState("");
  const [audit, setAudit] = useState<ProxyAuditEvent[]>([]);
  const [unlockCurrent, setUnlockCurrent] = useState("");
  const [unlockNew, setUnlockNew] = useState("");
  const [unlockConfirm, setUnlockConfirm] = useState("");
  const [unlockBusy, setUnlockBusy] = useState(false);
  const [unlockStatus, setUnlockStatus] = useState<string | null>(null);
  const [unlockError, setUnlockError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const savedTheme = useRef<Pick<SettingsType, "theme_mode" | "theme_palette" | "theme_accent"> | null>(
    null,
  );

  useEffect(() => {
    setDraft(settings);
    if (settings) {
      savedTheme.current = {
        theme_mode: settings.theme_mode,
        theme_palette: settings.theme_palette,
        theme_accent: settings.theme_accent,
      };
    }
  }, [settings]);

  // Discard an un-saved preview when leaving the page.
  useEffect(() => {
    return () => {
      const saved = savedTheme.current;
      if (saved) {
        applyTheme(saved.theme_mode, normalizePalette(saved.theme_palette), saved.theme_accent);
      }
    };
  }, []);

  const loadProxy = async () => {
    try {
      setProxy(await api.getProxyStatus());
      setProxyError(null);
    } catch (err) {
      setProxyError(err instanceof Error ? err.message : String(err));
    }
    try {
      setAudit((await api.getProxyAudit(8)).events);
    } catch {
      /* audit history is optional */
    }
  };

  useEffect(() => {
    void loadProxy();
    const timer = window.setInterval(() => void loadProxy(), 15000);
    return () => window.clearInterval(timer);
  }, []);

  if (!draft) {
    return <p className="text-sm text-subtle">Loading settings...</p>;
  }

  const update = <K extends keyof SettingsType>(key: K, value: SettingsType[K]) => {
    setDraft((current) => (current ? { ...current, [key]: value } : current));
  };

  const previewTheme = (next: SettingsType) => {
    applyTheme(next.theme_mode, normalizePalette(next.theme_palette), next.theme_accent);
  };

  const updateTheme = <K extends keyof SettingsType>(key: K, value: SettingsType[K]) => {
    setDraft((current) => {
      if (!current) return current;
      const next = { ...current, [key]: value };
      previewTheme(next);
      return next;
    });
  };

  const choosePalette = (palette: string) => {
    setDraft((current) => {
      if (!current) return current;
      const accent =
        palette === "custom" && !normalizeHex(current.theme_accent)
          ? "#0ea5e9"
          : current.theme_accent;
      const next = { ...current, theme_palette: palette, theme_accent: accent };
      previewTheme(next);
      return next;
    });
  };

  const resetTheme = () => {
    setDraft((current) =>
      current ? { ...current, theme_mode: "dark", theme_palette: "default", theme_accent: "" } : current,
    );
    applyTheme("dark", "default", "");
  };

  const handleSave = async () => {
    setError(null);
    setStatus(null);
    try {
      await saveSettings(draft);
      setStatus("Settings saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleExport = async () => {
    setError(null);
    setStatus(null);
    try {
      const data = await exportInventory(includeSecrets);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `fleet-inventory-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.json`;
      anchor.click();
      URL.revokeObjectURL(url);
      setStatus(includeSecrets ? "Exported inventory (with encrypted secrets)." : "Exported inventory (no secrets).");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleImportFile = async (file: File) => {
    setError(null);
    setStatus(null);
    try {
      const text = await file.text();
      const payload = JSON.parse(text) as InventoryExport;
      const count = await importInventory(payload, mergeImport);
      setStatus(`Imported ${count} host(s).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const saveUnlockPassword = async () => {
    setUnlockError(null);
    setUnlockStatus(null);
    if (!unlockNew) {
      setUnlockError("Enter an unlock password.");
      return;
    }
    if (unlockNew !== unlockConfirm) {
      setUnlockError("The new passwords do not match.");
      return;
    }
    setUnlockBusy(true);
    try {
      await api.setUnlockPassword(
        proxy?.has_unlock_password ? unlockCurrent : null,
        unlockNew,
      );
      setUnlockCurrent("");
      setUnlockNew("");
      setUnlockConfirm("");
      setUnlockStatus("Unlock password saved.");
      await loadProxy();
    } catch (err) {
      setUnlockError(err instanceof Error ? err.message : String(err));
    } finally {
      setUnlockBusy(false);
    }
  };

  const rolloutPolicy = async (remove: boolean) => {
    const selected = rolloutHost
      ? hosts.find((host) => host.id === rolloutHost)?.display_name || "the selected station"
      : "all enabled stations";
    const question = remove
      ? `Remove the Fleet proxy policy from ${selected}?`
      : `Install the Fleet proxy CA and PAC policy on ${selected}?`;
    if (!window.confirm(question)) return;
    setProxyError(null);
    setProxyNotice(null);
    setProxyBusy(true);
    try {
      const run = await api.rolloutProxy({
        host_ids: rolloutHost ? [rolloutHost] : null,
        remove,
      });
      setCurrentRun(run);
      openConsole();
      setProxyNotice("Started a policy run. Watch the output console for results.");
    } catch (err) {
      setProxyError(err instanceof Error ? err.message : String(err));
    } finally {
      setProxyBusy(false);
    }
  };

  const customAccent = normalizeHex(draft.theme_accent);

  return (
    <div className="space-y-5 pb-24">
      <PageHeader
        title="Settings"
        description="Global SSH defaults, password-lock proxy, appearance and inventory management."
      />

      <Panel>
        <h3 className="mb-3 text-sm font-semibold text-fg">SSH defaults</h3>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Default key path">
            <Input
              value={draft.default_key_path}
              onChange={(event) => update("default_key_path", event.target.value)}
              placeholder="C:\\Users\\you\\.ssh\\id_ed25519"
            />
          </Field>
          <Field label="Default timeout (s)">
            <Input
              type="number"
              min={1}
              value={draft.default_timeout_seconds}
              onChange={(event) => update("default_timeout_seconds", Number(event.target.value))}
            />
          </Field>
          <Field label="Default concurrency">
            <Input
              type="number"
              min={1}
              value={draft.default_concurrency}
              onChange={(event) => update("default_concurrency", Number(event.target.value))}
            />
          </Field>
          <Field label="Max concurrency">
            <Input
              type="number"
              min={1}
              value={draft.max_concurrency}
              onChange={(event) => update("max_concurrency", Number(event.target.value))}
            />
          </Field>
          <Field label="Default shell">
            <Select
              value={draft.default_shell}
              onChange={(event) => update("default_shell", event.target.value as SettingsType["default_shell"])}
            >
              <option value="powershell">PowerShell</option>
              <option value="cmd">CMD</option>
            </Select>
          </Field>
          <Field label="Host key policy">
            <Select
              value={draft.host_key_policy}
              onChange={(event) => update("host_key_policy", event.target.value as SettingsType["host_key_policy"])}
            >
              <option value="pin">Pin on first use</option>
              <option value="strict">Strict (known_hosts)</option>
              <option value="accept">Accept all (insecure)</option>
            </Select>
          </Field>
          <Field label="Execution flags" className="sm:col-span-2">
            <Input value={draft.exec_flags} onChange={(event) => update("exec_flags", event.target.value)} />
          </Field>
          <Field label="Health interval (s)">
            <Input
              type="number"
              min={5}
              value={draft.health_interval_seconds}
              onChange={(event) => update("health_interval_seconds", Number(event.target.value))}
            />
          </Field>
        </div>
      </Panel>

      <Panel>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-fg">Appearance</h3>
            <p className="text-[11px] text-faint">
              Preview applies instantly; save to keep it for everyone.
            </p>
          </div>
          <Button size="sm" onClick={resetTheme}>
            Reset to default
          </Button>
        </div>

        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <div>
            <span className="text-xs font-medium text-subtle">Mode</span>
            <SegmentedControl
              value={draft.theme_mode}
              options={[
                { value: "dark", label: "Dark" },
                { value: "light", label: "Light" },
                { value: "system", label: "System" },
              ]}
              onChange={(value) => updateTheme("theme_mode", value)}
            />
            <p className="mt-1 text-[11px] text-faint">System follows the Windows app theme.</p>
          </div>

          <div>
            <span className="text-xs font-medium text-subtle">Accent</span>
            <div className="mt-1 flex flex-wrap gap-1.5">
              {PALETTES.map((palette) => {
                const selected = draft.theme_palette === palette.id;
                const swatch =
                  palette.id === "custom" && customAccent ? customAccent : palette.swatch;
                return (
                  <button
                    key={palette.id}
                    type="button"
                    onClick={() => choosePalette(palette.id)}
                    aria-pressed={selected}
                    className={
                      selected
                        ? "inline-flex items-center gap-1.5 rounded-md border border-accent bg-accent/10 px-2 py-1 text-[11px] font-medium text-accent-text"
                        : "inline-flex items-center gap-1.5 rounded-md border border-line-strong px-2 py-1 text-[11px] text-subtle transition hover:border-subtle hover:text-muted"
                    }
                  >
                    <span
                      className="h-2.5 w-2.5 rounded-full border border-black/10"
                      style={{ backgroundColor: swatch }}
                    />
                    {palette.label}
                  </button>
                );
              })}
            </div>
            <p className="mt-1 text-[11px] text-faint">
              Applies to buttons, links, focus rings and selection states.
            </p>
          </div>
        </div>

        {draft.theme_palette === "custom" ? (
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-subtle">Custom color</span>
            <input
              type="color"
              aria-label="Pick custom accent color"
              value={customAccent || "#0ea5e9"}
              onChange={(event) => updateTheme("theme_accent", event.target.value)}
              className="h-8 w-12 cursor-pointer rounded-md border border-line-strong bg-surface p-0.5"
            />
            <input
              type="text"
              value={draft.theme_accent}
              onChange={(event) => updateTheme("theme_accent", event.target.value)}
              placeholder="#0ea5e9"
              spellCheck={false}
              className="w-32 rounded-md border border-line-strong bg-surface px-2 py-1.5 font-mono text-xs uppercase text-fg outline-none transition placeholder:text-faint focus:border-accent focus:ring-2 focus:ring-accent/20"
            />
            {!customAccent && draft.theme_accent ? (
              <span className="text-[11px] text-warning">Use a 6-digit hex like #0ea5e9.</span>
            ) : null}
          </div>
        ) : null}
      </Panel>

      <Panel>
        <h3 className="mb-1 text-sm font-semibold text-fg">Domain blocks</h3>
        <p className="mb-3 text-[11px] text-faint">
          When a station that missed a block comes back online, retry it automatically.
        </p>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label className="flex items-center gap-2 text-xs text-subtle">
            <input
              type="checkbox"
              checked={draft.blocks_auto_retry ?? true}
              onChange={(event) => update("blocks_auto_retry", event.target.checked)}
              className="h-4 w-4 accent-accent"
            />
            Auto-retry offline PCs
          </label>
          <Field label="Retry delay (s)">
            <Input
              type="number"
              min={5}
              value={draft.blocks_auto_retry_debounce_seconds ?? 20}
              onChange={(event) =>
                update("blocks_auto_retry_debounce_seconds", Number(event.target.value))
              }
            />
          </Field>
          <Field label="Retry cooldown (s)">
            <Input
              type="number"
              min={60}
              value={draft.blocks_auto_retry_cooldown_seconds ?? 600}
              onChange={(event) =>
                update("blocks_auto_retry_cooldown_seconds", Number(event.target.value))
              }
            />
          </Field>
        </div>
      </Panel>

      <Panel>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-fg">Password lock proxy</h3>
            <p className="text-[11px] text-faint">
              Puts password-locked domains behind the Fleet approval page instead of the hosts file.
              Stations receive a PAC and the Fleet CA. Grants end when the browser closes (max{" "}
              {proxy?.grant_hours ?? 12} h).
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span
              className={clsx(
                "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5",
                proxy?.running
                  ? "border-success/40 bg-success/10 text-success"
                  : "border-warning/45 bg-warning/10 text-warning",
              )}
            >
              <span
                className={clsx(
                  "h-1.5 w-1.5 rounded-full",
                  proxy?.running ? "bg-success" : "bg-warning",
                )}
              />
              {proxy
                ? proxy.running
                  ? proxy.healthy
                    ? "Proxy healthy"
                    : "Proxy starting"
                  : "Proxy stopped"
                : "Proxy loading"}
            </span>
            <span
              className={clsx(
                "rounded-full border px-2 py-0.5",
                proxy?.ca_ready
                  ? "border-success/40 bg-success/10 text-success"
                  : "border-warning/45 bg-warning/10 text-warning",
              )}
            >
              CA {proxy?.ca_ready ? "ready" : "missing"}
            </span>
            <Button size="sm" onClick={() => void loadProxy()}>
              Refresh
            </Button>
          </div>
        </div>

        {proxyError ? (
          <Alert tone="danger" className="mt-3">
            {proxyError}
          </Alert>
        ) : null}
        {proxyNotice ? (
          <Alert tone="info" className="mt-3">
            {proxyNotice}
          </Alert>
        ) : null}

        {proxy ? (
          <div className="mt-4 grid gap-3 text-[11px] sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <span className="text-faint">Proxy endpoint</span>
              <p className="mt-0.5 break-all font-mono text-muted">{proxy.proxy_url}</p>
            </div>
            <div>
              <span className="text-faint">PAC URL</span>
              <p className="mt-0.5 break-all font-mono text-muted">{proxy.pac_url}</p>
            </div>
            <div>
              <span className="text-faint">Password locks</span>
              <p className="mt-0.5 text-muted">{proxy.domains} domain(s)</p>
            </div>
            <div>
              <span className="text-faint">CA thumbprint</span>
              <p className="mt-0.5 break-all font-mono text-muted">
                {proxy.ca_thumbprint || "not generated"}
              </p>
            </div>
          </div>
        ) : (
          <p className="mt-3 text-xs text-subtle">Loading proxy status...</p>
        )}

        <div className="mt-4 rounded-lg border border-line bg-app/40 p-3">
          <h4 className="text-xs font-semibold text-fg">Password page message</h4>
          <p className="mt-0.5 text-[11px] text-faint">
            Shown above the password field on station password-lock pages. Leave blank to use the
            default message. Save settings to apply it.
          </p>
          <Field label="Message" className="mt-3">
            <textarea
              rows={3}
              value={draft.password_lock_message}
              onChange={(event) => update("password_lock_message", event.target.value)}
              className={clsx(inputClass, "resize-y")}
            />
          </Field>
        </div>

        <div className="mt-4 rounded-lg border border-line bg-app/40 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h4 className="text-xs font-semibold text-fg">Unlock password</h4>
              <p className="mt-0.5 text-[11px] text-faint">
                Used only on the station approval page. It is separate from the dashboard login.
              </p>
            </div>
            <span
              className={clsx(
                "rounded-full border px-2 py-0.5 text-[10px]",
                proxy?.has_unlock_password
                  ? "border-success/40 bg-success/10 text-success"
                  : "border-warning/45 bg-warning/10 text-warning",
              )}
            >
              {proxy?.has_unlock_password ? "Configured" : "Not configured"}
            </span>
          </div>
          <div className="mt-3 grid gap-2 sm:grid-cols-3">
            {proxy?.has_unlock_password ? (
              <Field label="Current password">
                <Input
                  type="password"
                  value={unlockCurrent}
                  autoComplete="current-password"
                  onChange={(event) => setUnlockCurrent(event.target.value)}
                />
              </Field>
            ) : null}
            <Field label="New password">
              <Input
                type="password"
                value={unlockNew}
                autoComplete="new-password"
                onChange={(event) => setUnlockNew(event.target.value)}
              />
            </Field>
            <Field label="Confirm new password">
              <Input
                type="password"
                value={unlockConfirm}
                autoComplete="new-password"
                onChange={(event) => setUnlockConfirm(event.target.value)}
              />
            </Field>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <Button
              variant="primary"
              size="sm"
              onClick={() => void saveUnlockPassword()}
              disabled={unlockBusy || !unlockNew || !unlockConfirm}
            >
              {unlockBusy
                ? "Saving..."
                : proxy?.has_unlock_password
                  ? "Change password"
                  : "Set password"}
            </Button>
            {unlockStatus ? (
              <span className="text-[11px] text-success">{unlockStatus}</span>
            ) : null}
            {unlockError ? <span className="text-[11px] text-danger">{unlockError}</span> : null}
          </div>
        </div>

        <div className="mt-4 rounded-lg border border-line bg-app/40 p-3">
          <h4 className="text-xs font-semibold text-fg">Station policy</h4>
          <p className="mt-0.5 text-[11px] text-faint">
            Installs the Fleet CA into the machine root store, sets the PAC for Chrome/Edge/Firefox
            and disables DoH/QUIC. Start with one station, verify a password lock, then apply to all.
          </p>
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <Field label="Scope" className="min-w-[220px]">
              <Select value={rolloutHost} onChange={(event) => setRolloutHost(event.target.value)}>
                <option value="">All enabled stations ({hosts.filter((host) => host.enabled).length})</option>
                {hosts
                  .filter((host) => host.enabled)
                  .map((host) => (
                    <option key={host.id} value={host.id}>
                      {host.display_name}
                    </option>
                  ))}
              </Select>
            </Field>
            <Button size="sm" onClick={() => void rolloutPolicy(false)} disabled={proxyBusy}>
              {proxyBusy ? "Starting..." : "Apply policy"}
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={() => void rolloutPolicy(true)}
              disabled={proxyBusy}
            >
              Remove policy
            </Button>
            <a
              href={proxy?.ca_download_url ?? "/api/proxy/ca"}
              download
              className="inline-flex items-center rounded-md border border-line-strong px-2.5 py-1.5 text-xs text-muted transition hover:border-subtle hover:text-fg"
            >
              Download CA
            </a>
          </div>
        </div>

        {audit.length > 0 ? (
          <div className="mt-4">
            <div className="flex items-center justify-between gap-2">
              <h4 className="text-xs font-semibold text-fg">Recent unlock activity</h4>
              <Button size="sm" variant="ghost" onClick={() => void loadProxy()}>
                Refresh
              </Button>
            </div>
            <div className="mt-2 space-y-1">
              {audit.map((event, index) => (
                <div
                  key={`${event.ts}-${index}`}
                  className="flex flex-wrap items-center gap-2 rounded-md border border-line bg-app/40 px-2.5 py-1.5 text-[11px]"
                >
                  <span className="font-mono text-faint">
                    {new Date(event.ts).toLocaleString()}
                  </span>
                  <span
                    className={clsx(
                      "rounded-full border px-1.5 py-0.5 text-[10px]",
                      event.event === "allowed"
                        ? "border-success/40 bg-success/10 text-success"
                        : event.event === "denied" || event.event === "rate_limited"
                          ? "border-danger/40 bg-danger/10 text-danger"
                          : "border-line-strong bg-raised text-subtle",
                    )}
                  >
                    {event.event}
                  </span>
                  {event.domain ? (
                    <span className="font-mono text-muted">{event.domain}</span>
                  ) : null}
                  {event.client_ip ? <span className="text-faint">{event.client_ip}</span> : null}
                  {event.user ? <span className="text-faint">by {event.user}</span> : null}
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </Panel>

      <Panel>
        <h3 className="mb-3 text-sm font-semibold text-fg">Inventory import / export</h3>
        <div className="flex flex-wrap items-center gap-4">
          <Button onClick={() => void handleExport()}>Export JSON</Button>
          <label className="flex items-center gap-2 text-xs text-subtle">
            <input
              type="checkbox"
              checked={includeSecrets}
              onChange={(event) => setIncludeSecrets(event.target.checked)}
              className="accent-accent"
            />
            Include encrypted secrets
          </label>
          <span className="text-faint">|</span>
          <Button onClick={() => fileRef.current?.click()}>Import JSON</Button>
          <label className="flex items-center gap-2 text-xs text-subtle">
            <input
              type="checkbox"
              checked={mergeImport}
              onChange={(event) => setMergeImport(event.target.checked)}
              className="accent-accent"
            />
            Merge (keep existing)
          </label>
          <input
            ref={fileRef}
            type="file"
            accept="application/json"
            className="hidden"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void handleImportFile(file);
            }}
          />
        </div>
        <p className="mt-3 text-[11px] text-faint">
          Exports without secrets omit passwords; re-enter them after import. Encrypted secrets can only be restored with
          the same MASTER_KEY.
        </p>
      </Panel>

      <div className="sticky bottom-4 z-10 flex flex-wrap items-center gap-3 rounded-xl border border-line bg-surface/95 p-3 shadow-soft backdrop-blur">
        <Button variant="primary" onClick={() => void handleSave()}>
          Save settings
        </Button>
        <span className="text-[11px] text-faint">Changes apply fleet-wide after saving.</span>
        {status ? <Alert tone="success" className="ml-auto py-1">{status}</Alert> : null}
        {error ? <Alert tone="danger" className="ml-auto py-1">{error}</Alert> : null}
      </div>
    </div>
  );
}
