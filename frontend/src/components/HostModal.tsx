import { useEffect, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import clsx from "clsx";

import { useFleetStore } from "../store/useFleetStore";
import type { AuthType, Host, HostInput, ShellName, TestHostInput, TestResult } from "../types";

const inputClass =
  "w-full rounded-md border border-line-strong bg-surface px-3 py-2 text-sm text-fg outline-none focus:border-accent";

const labelClass = "text-xs font-medium text-subtle";

export function HostModal({
  open,
  onOpenChange,
  host,
  prefill,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  host?: Host;
  prefill?: { host?: string; display_name?: string };
}) {
  const createHost = useFleetStore((state) => state.createHost);
  const updateHost = useFleetStore((state) => state.updateHost);
  const testHost = useFleetStore((state) => state.testHost);
  const testAdhoc = useFleetStore((state) => state.testAdhoc);

  const isEdit = Boolean(host);

  const [displayName, setDisplayName] = useState("");
  const [notes, setNotes] = useState("");
  const [address, setAddress] = useState("");
  const [port, setPort] = useState(22);
  const [username, setUsername] = useState("");
  const [authType, setAuthType] = useState<AuthType>("password");
  const [password, setPassword] = useState("");
  const [keyPath, setKeyPath] = useState("");
  const [keyPassphrase, setKeyPassphrase] = useState("");
  const [shell, setShell] = useState<ShellName>("powershell");
  const [tags, setTags] = useState("");
  const [enabled, setEnabled] = useState(true);

  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setDisplayName(host?.display_name ?? prefill?.display_name ?? "");
    setNotes(host?.notes ?? "");
    setAddress(host?.host ?? prefill?.host ?? "");
    setPort(host?.port ?? 22);
    setUsername(host?.username ?? "");
    setAuthType(host?.auth_type ?? "password");
    setPassword("");
    setKeyPath(host?.key_path ?? "");
    setKeyPassphrase("");
    setShell(host?.shell ?? "powershell");
    setTags((host?.tags ?? []).join(", "));
    setEnabled(host?.enabled ?? true);
    setResult(null);
    setError(null);
  }, [open, host, prefill]);

  const buildInput = (): HostInput => ({
    display_name: displayName.trim() || address.trim(),
    notes,
    host: address.trim(),
    port: Number(port) || 22,
    username: username.trim(),
    auth_type: authType,
    password: password ? password : undefined,
    key_path: keyPath.trim() || undefined,
    key_passphrase: keyPassphrase ? keyPassphrase : undefined,
    shell,
    tags: tags
      .split(",")
      .map((tag) => tag.trim())
      .filter(Boolean),
    enabled,
  });

  const buildTestInput = (): TestHostInput => ({
    host: address.trim(),
    port: Number(port) || 22,
    username: username.trim(),
    auth_type: authType,
    password: password || undefined,
    key_path: keyPath.trim() || undefined,
    key_passphrase: keyPassphrase || undefined,
  });

  const handleTest = async () => {
    setTesting(true);
    setResult(null);
    try {
      if (isEdit && host && !password && !keyPassphrase) {
        setResult(await testHost(host.id));
      } else {
        setResult(await testAdhoc(buildTestInput()));
      }
    } catch (err) {
      setResult({ ok: false, error: err instanceof Error ? err.message : String(err) });
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    setError(null);
    if (!address.trim() || !username.trim()) {
      setError("Host/IP and username are required");
      return;
    }
    if (!isEdit && authType === "password" && !password) {
      setError("Password is required for password auth");
      return;
    }
    if (authType === "key" && !keyPath.trim()) {
      setError("Key path is required for key auth");
      return;
    }
    setSaving(true);
    try {
      if (isEdit && host) {
        const input = buildInput();
        const partial: Partial<HostInput> = { ...input };
        if (!password) delete partial.password;
        if (!keyPassphrase) delete partial.key_passphrase;
        await updateHost(host.id, partial);
      } else {
        await createHost(buildInput());
      }
      onOpenChange(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-scrim/70 backdrop-blur-sm" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 max-h-[90vh] w-[min(720px,94vw)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border border-line-strong bg-surface p-5 shadow-strong">
          <Dialog.Title className="text-lg font-semibold text-fg">
            {isEdit ? `Edit ${host?.display_name}` : "Add new PC"}
          </Dialog.Title>
          <Dialog.Description className="mt-1 text-xs text-subtle">
            Credentials are encrypted at rest on the server and never returned to the browser.
          </Dialog.Description>

          {!isEdit && prefill?.host ? (
            <p className="mt-3 rounded border border-accent/40 bg-accent/10 px-3 py-2 text-xs text-accent-text">
              Detected from this browser: <span className="font-mono">{prefill.host}</span>. Enter the Windows username and
              password used on that PC.
            </p>
          ) : null}

          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <label className={clsx("sm:col-span-2", labelClass)}>
              Display name
              <input className={inputClass} value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="Lab PC 04" />
            </label>

            <label className={clsx("sm:col-span-2", labelClass)}>
              Notes / description
              <input className={inputClass} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Lab PC 04 - GPU server" />
            </label>

            <label className={labelClass}>
              Host / IP
              <input className={inputClass} value={address} onChange={(e) => setAddress(e.target.value)} placeholder="192.168.1.10" />
            </label>

            <label className={labelClass}>
              SSH port
              <input className={inputClass} type="number" min={1} value={port} onChange={(e) => setPort(Number(e.target.value))} />
            </label>

            <label className={labelClass}>
              Username
              <input className={inputClass} value={username} onChange={(e) => setUsername(e.target.value)} placeholder="Administrator" />
              <span className="mt-1 block text-[11px] text-faint">
                Local Windows account name on that PC (run <code>whoami</code> there).
              </span>
            </label>

            <label className={labelClass}>
              Auth method
              <select className={inputClass} value={authType} onChange={(e) => setAuthType(e.target.value as AuthType)}>
                <option value="password">Password</option>
                <option value="key">SSH key</option>
              </select>
            </label>

            {authType === "password" ? (
              <label className={clsx("sm:col-span-2", labelClass)}>
                Password {isEdit ? "(leave blank to keep current)" : ""}
                <input
                  className={inputClass}
                  type="password"
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={isEdit ? "unchanged" : ""}
                />
                <span className="mt-1 block text-[11px] text-faint">
                  The Windows sign-in password for that local account — not the PIN.
                </span>
              </label>
            ) : (
              <>
                <label className={labelClass}>
                  Key path (server filesystem)
                  <input className={inputClass} value={keyPath} onChange={(e) => setKeyPath(e.target.value)} placeholder="C:\\Users\\you\\.ssh\\id_ed25519" />
                </label>
                <label className={labelClass}>
                  Key passphrase {isEdit ? "(blank = keep)" : ""}
                  <input
                    className={inputClass}
                    type="password"
                    value={keyPassphrase}
                    onChange={(e) => setKeyPassphrase(e.target.value)}
                  />
                </label>
              </>
            )}

            <label className={labelClass}>
              Default shell
              <select className={inputClass} value={shell} onChange={(e) => setShell(e.target.value as ShellName)}>
                <option value="powershell">PowerShell</option>
                <option value="cmd">CMD</option>
              </select>
            </label>

            <label className={labelClass}>
              Tags (comma separated)
              <input className={inputClass} value={tags} onChange={(e) => setTags(e.target.value)} placeholder="lab, gpu" />
            </label>

            <label className="flex items-center gap-2 text-sm text-muted sm:col-span-2">
              <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
              Enabled (included in health checks and batch actions)
            </label>
          </div>

          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => void handleTest()}
              disabled={testing || !address.trim() || !username.trim()}
              className="rounded-md bg-raised px-3 py-2 text-xs font-medium text-fg hover:bg-line-strong disabled:opacity-50"
            >
              {testing ? "Testing..." : "Test SSH connection"}
            </button>
            {result ? (
              <span className={clsx("text-xs", result.ok ? "text-success" : "text-danger")}>
                {result.ok
                  ? `OK · ${result.hostname ?? ""} · ${result.os ?? ""} ${result.is_admin ? "(admin)" : "(standard)"}`
                  : result.error ?? "Connection failed"}
              </span>
            ) : null}
          </div>

          {error ? <p className="mt-3 rounded border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p> : null}

          <div className="mt-5 flex justify-end gap-2">
            <Dialog.Close asChild>
              <button type="button" className="rounded-md border border-line-strong px-4 py-2 text-sm text-muted hover:border-subtle">
                Cancel
              </button>
            </Dialog.Close>
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saving}
              className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-accent-fg hover:bg-accent/90 disabled:opacity-50"
            >
              {saving ? "Saving..." : isEdit ? "Save changes" : "Add PC"}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
