import { useEffect, useState } from "react";
import clsx from "clsx";

import { api, ApiError } from "../api/client";
import { Checkbox } from "../components/Checkbox";
import { ChevronIcon } from "../components/ChevronIcon";
import { StatusBadge } from "../components/StatusBadge";
import {
  Alert,
  Button,
  EmptyState,
  Field,
  Input,
  PageHeader,
  Panel,
  SegmentedControl,
} from "../components/ui";
import { useFleetStore } from "../store/useFleetStore";
import type {
  BlockListResponse,
  BlockLockMode,
  DomainBlock,
  DomainValidation,
  ProxyStatus,
} from "../types";

const EMPTY_SELECTION: ReadonlySet<string> = new Set();

const STATE_BADGE: Record<DomainBlock["state"], string> = {
  applying: "running",
  active: "success",
  partial: "partial",
  removing: "busy",
  remove_partial: "partial",
};

function message(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}

export function Blocks() {
  const [blocks, setBlocks] = useState<DomainBlock[]>([]);
  const [backend, setBackend] = useState("hosts");
  const [domain, setDomain] = useState("");
  const [lockMode, setLockMode] = useState<BlockLockMode>("full");
  const [validation, setValidation] = useState<DomainValidation | null>(null);
  const [proxy, setProxy] = useState<ProxyStatus | null>(null);
  const [proxyError, setProxyError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [busyAll, setBusyAll] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [selectedByBlock, setSelectedByBlock] = useState<Record<string, Set<string>>>({});
  const [savingAuto, setSavingAuto] = useState(false);
  const setCurrentRun = useFleetStore((state) => state.setCurrentRun);
  const openConsole = useFleetStore((state) => state.openConsole);
  const settings = useFleetStore((state) => state.settings);
  const saveSettings = useFleetStore((state) => state.saveSettings);

  const refresh = async () => {
    const data: BlockListResponse = await api.listBlocks();
    setBlocks(data.blocks);
    setBackend(data.backend);
    setSelectedByBlock((current) => {
      let changed = false;
      const next: Record<string, Set<string>> = {};
      for (const [blockId, ids] of Object.entries(current)) {
        const block = data.blocks.find((item) => item.id === blockId);
        if (!block) {
          changed = true;
          continue;
        }
        const valid = new Set(Object.keys(block.hosts));
        const kept = new Set([...ids].filter((hostId) => valid.has(hostId)));
        if (kept.size !== ids.size) changed = true;
        if (kept.size > 0) next[blockId] = kept;
      }
      return changed ? next : current;
    });
  };

  const refreshProxy = async () => {
    try {
      setProxy(await api.getProxyStatus());
      setProxyError(null);
    } catch (err) {
      setProxyError(message(err));
    }
  };

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        await refresh();
        if (active) setError(null);
      } catch (err) {
        if (active) setError(message(err));
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), 3000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    void refreshProxy();
    const timer = window.setInterval(() => void refreshProxy(), 30000);
    return () => window.clearInterval(timer);
  }, []);

  const check = async () => {
    setError(null);
    setNotice(null);
    setValidation(null);
    try {
      setValidation(await api.validateDomain(domain));
    } catch (err) {
      setError(message(err));
    }
  };

  const add = async () => {
    setError(null);
    setNotice(null);
    if (lockMode === "password" && proxy && !proxy.has_unlock_password) {
      setError("Set the password-lock unlock password in Settings before adding a password lock.");
      return;
    }
    setBusy(true);
    try {
      const result = await api.addBlock(domain, undefined, lockMode);
      if (lockMode === "password") {
        setNotice(
          `Password lock active for ${result.domain}. Stations will see the Fleet approval page ` +
            `when they visit it.`,
        );
      } else {
        setNotice(
          `Blocking ${result.domain} on ${Object.keys(result.hosts).length} PC(s). ` +
            `Use Retry failed if any station is offline.`,
        );
      }
      setDomain("");
      setValidation(null);
      await refresh();
      await refreshProxy();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  };

  const selectionFor = (blockId: string): ReadonlySet<string> =>
    selectedByBlock[blockId] ?? EMPTY_SELECTION;

  const setSelection = (blockId: string, ids: Iterable<string>) => {
    setSelectedByBlock((current) => {
      const next = { ...current };
      const values = new Set(ids);
      if (values.size > 0) next[blockId] = values;
      else delete next[blockId];
      return next;
    });
  };

  const toggleHost = (block: DomainBlock, hostId: string) => {
    const next = new Set(selectionFor(block.id));
    if (next.has(hostId)) next.delete(hostId);
    else next.add(hostId);
    setSelection(block.id, next);
  };

  const selectFailed = (block: DomainBlock) => {
    setSelection(
      block.id,
      Object.entries(block.hosts)
        .filter(([, host]) => host.status !== "success")
        .map(([hostId]) => hostId),
    );
  };

  const selectAll = (block: DomainBlock) => {
    setSelection(block.id, Object.keys(block.hosts));
  };

  const clearSelection = (blockId: string) => {
    setSelection(blockId, []);
  };

  const retry = async (block: DomainBlock) => {
    const selected = [...selectionFor(block.id)];
    const failedIds = Object.entries(block.hosts)
      .filter(([, host]) => host.status !== "success")
      .map(([hostId]) => hostId);
    const targets = selected.length > 0 ? selected : failedIds;
    if (targets.length === 0) return;
    setError(null);
    setNotice(null);
    setBusyId(block.id);
    try {
      const result = await api.retryBlock(block.id, selected.length > 0 ? targets : undefined);
      setNotice(
        selected.length > 0
          ? `Retrying ${targets.length} selected PC(s) for ${result.domain}.`
          : `Retrying ${targets.length} failed PC(s) for ${result.domain}.`,
      );
      if (selected.length > 0) clearSelection(block.id);
      await refresh();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusyId(null);
    }
  };

  const retryAll = async () => {
    setError(null);
    setNotice(null);
    setBusyAll(true);
    try {
      const result = await api.retryAllBlocks();
      if (result.total_hosts === 0) {
        setNotice("No failed hosts to retry.");
      } else {
        const names = result.launched.map((item) => item.domain).join(", ");
        setNotice(
          `Retrying ${result.total_hosts} failed PC(s) across ${result.launched.length} domain(s): ${names}.`,
        );
      }
      await refresh();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusyAll(false);
    }
  };

  const toggleAutoRetry = async () => {
    if (!settings || savingAuto) return;
    const next = !(settings.blocks_auto_retry ?? true);
    setError(null);
    setNotice(null);
    setSavingAuto(true);
    try {
      await saveSettings({ ...settings, blocks_auto_retry: next });
      setNotice(`Auto-retry ${next ? "enabled" : "disabled"} for stations that come back online.`);
    } catch (err) {
      setError(message(err));
    } finally {
      setSavingAuto(false);
    }
  };

  const toggle = (blockId: string) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(blockId)) next.delete(blockId);
      else next.add(blockId);
      return next;
    });
  };

  const unblock = async (block: DomainBlock) => {
    const passwordLock = (block.lock_mode ?? "full") === "password";
    const question = passwordLock
      ? `Remove the password lock for ${block.domain}?`
      : `Remove the block for ${block.domain} from every PC?`;
    if (!window.confirm(question)) return;
    setError(null);
    setBusyId(block.id);
    try {
      await api.removeBlock(block.id);
      setNotice(
        passwordLock
          ? `Password lock removed for ${block.domain}.`
          : `Removing the block for ${block.domain} from every PC.`,
      );
      await refresh();
      await refreshProxy();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusyId(null);
    }
  };

  const viewRun = async (block: DomainBlock) => {
    if (!block.last_run_id) return;
    setError(null);
    try {
      setCurrentRun(await api.getRun(block.last_run_id));
      openConsole();
    } catch (err) {
      setError(message(err));
    }
  };

  const failedTotal = blocks.reduce(
    (sum, block) =>
      (block.lock_mode ?? "full") === "password"
        ? sum
        : sum + Object.values(block.hosts).filter((host) => host.status !== "success").length,
    0,
  );
  const autoRetry = settings?.blocks_auto_retry ?? true;
  const anyInFlight = blocks.some(
    (block) => block.state === "applying" || block.state === "removing",
  );

  return (
    <div className="space-y-5">
      <PageHeader
        title="Domain blocks"
        description={`Full lock uses a ${backend} file entry; password lock shows the Fleet approval page through the proxy.`}
        actions={
          <>
            <label className="flex items-center gap-2 text-[11px] text-subtle">
              <input
                type="checkbox"
                checked={autoRetry}
                disabled={!settings || savingAuto}
                onChange={() => void toggleAutoRetry()}
                className="h-3.5 w-3.5 accent-accent"
              />
              Auto-retry offline PCs
            </label>
            <Button
              variant="warning"
              onClick={() => void retryAll()}
              disabled={busyAll || anyInFlight || failedTotal === 0}
            >
              {busyAll ? "Retrying..." : `Retry all failed (${failedTotal})`}
            </Button>
            <Button onClick={() => void refresh()}>Refresh</Button>
          </>
        }
      />

      <Panel>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Domain" className="min-w-[240px] flex-1">
            <Input
              value={domain}
              spellCheck={false}
              placeholder="poki.com"
              onChange={(event) => {
                setDomain(event.target.value);
                setValidation(null);
              }}
              onKeyDown={(event) => {
                if (event.key === "Enter") void check();
              }}
            />
          </Field>
          <Button onClick={() => void check()} disabled={!domain.trim() || busy}>
            Check domain
          </Button>
          <Button
            variant="primary"
            onClick={() => void add()}
            disabled={
              !domain.trim() ||
              busy ||
              (lockMode === "password" && proxy !== null && !proxy.has_unlock_password)
            }
          >
            {busy ? "Adding..." : lockMode === "password" ? "Add password lock" : "Block on all PCs"}
          </Button>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-3">
          <span className="text-xs font-medium text-subtle">Lock type</span>
          <SegmentedControl
            value={lockMode}
            options={[
              { value: "full", label: "Full lock" },
              { value: "password", label: "Password lock" },
            ]}
            onChange={(value) => {
              setLockMode(value);
              setError(null);
              setNotice(null);
            }}
          />
          <span className="text-[11px] text-faint">
            {lockMode === "full"
              ? "Adds a hosts-file entry on every station. Fast and absolute."
              : "Routes the domain through the Fleet approval proxy instead of the hosts file."}
          </span>
        </div>
        {lockMode === "password" && proxy && !proxy.has_unlock_password ? (
          <Alert tone="warning" className="mt-2">
            Set the unlock password in Settings before adding a password lock.
          </Alert>
        ) : null}
        {proxyError ? (
          <p className="mt-2 text-[11px] text-warning">Proxy status unavailable: {proxyError}</p>
        ) : null}

        {validation ? (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px]">
            <span className="text-success">Valid domain</span>
            {validation.names.map((name) => (
              <span key={name} className="rounded bg-raised px-2 py-0.5 font-mono text-muted">
                {name}
              </span>
            ))}
            <span className="text-faint">resolves to {validation.resolved.join(", ")}</span>
          </div>
        ) : null}
        {error ? <p className="mt-3 text-xs text-danger">{error}</p> : null}
        {notice ? <p className="mt-3 text-xs text-success">{notice}</p> : null}
      </Panel>

      {blocks.length === 0 ? (
        <EmptyState
          title="No domain blocks yet."
          description="Add a domain above for a full hosts-file block or a password-locked approval page."
        />
      ) : (
        <div className="space-y-3">
          {blocks.map((block) => {
            const passwordLock = (block.lock_mode ?? "full") === "password";
            const failed = passwordLock
              ? []
              : Object.entries(block.hosts).filter(([, host]) => host.status !== "success");
            const selection = selectionFor(block.id);
            const selectedCount = selection.size;
            const hasSelection = selectedCount > 0;
            const inFlight = busyId === block.id || block.state === "applying" || block.state === "removing";
            const isOpen = expanded.has(block.id);
            return (
              <div key={block.id} className="rounded-xl border border-line bg-surface p-4">
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => toggle(block.id)}
                    aria-expanded={isOpen}
                    className="flex items-center gap-2 text-left"
                  >
                    <span className="rounded-md p-1 text-subtle transition hover:bg-raised hover:text-fg">
                      <ChevronIcon up={isOpen} />
                    </span>
                    <span className="font-mono text-sm font-semibold text-fg">{block.domain}</span>
                    <StatusBadge status={STATE_BADGE[block.state]} />
                    <span
                      className={clsx(
                        "rounded-full border px-2 py-0.5 text-[10px] font-medium",
                        passwordLock
                          ? "border-warning/45 bg-warning/10 text-warning"
                          : "border-line-strong bg-raised text-subtle",
                      )}
                    >
                      {passwordLock ? "Password lock" : "Full lock"}
                    </span>
                  </button>
                  <span className="text-[11px] text-faint">
                    {block.action === "remove"
                      ? "unblocking"
                      : passwordLock
                        ? "approval page"
                        : "blocking"}{" "}
                    · {new Date(block.updated_at).toLocaleString()}
                  </span>
                  <div className="ml-auto flex flex-wrap items-center gap-2">
                    {!passwordLock ? (
                      <>
                        <button
                          type="button"
                          onClick={() => void viewRun(block)}
                          disabled={!block.last_run_id}
                          className="rounded-md border border-line-strong px-2.5 py-1 text-[11px] text-muted hover:border-subtle disabled:opacity-40"
                        >
                          View output
                        </button>
                        <button
                          type="button"
                          onClick={() => void retry(block)}
                          disabled={inFlight || (!hasSelection && failed.length === 0)}
                          className="rounded-md border border-warning/45 px-2.5 py-1 text-[11px] text-warning hover:border-warning disabled:opacity-40"
                        >
                          {inFlight
                            ? "Working..."
                            : hasSelection
                              ? `Retry selected (${selectedCount})`
                              : `Retry failed (${failed.length})`}
                        </button>
                        {hasSelection && !inFlight ? (
                          <button
                            type="button"
                            onClick={() => clearSelection(block.id)}
                            className="rounded-md px-1.5 py-1 text-[11px] text-subtle hover:text-fg"
                          >
                            Clear
                          </button>
                        ) : null}
                      </>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => void unblock(block)}
                      disabled={inFlight}
                      className="rounded-md border border-danger/40 px-2.5 py-1 text-[11px] text-danger hover:border-danger disabled:opacity-40"
                    >
                      Unblock
                    </button>
                  </div>
                </div>

                {isOpen ? (
                  passwordLock ? (
                    <>
                      <div className="mt-3 flex flex-wrap gap-1.5">
                        {block.names.map((name) => (
                          <span
                            key={name}
                            className="rounded bg-raised px-2 py-0.5 font-mono text-[11px] text-subtle"
                          >
                            {name}
                          </span>
                        ))}
                      </div>
                      <div className="mt-3 rounded-lg border border-line bg-app/40 p-3 text-[11px] text-subtle">
                        <p>
                          No hosts-file entry is created. Stations route only this domain through
                          the Fleet approval proxy; everything else stays direct.
                        </p>
                        <p className="mt-1 text-faint">
                          A correct unlock grants access until the browser closes, capped at{" "}
                          {proxy?.grant_hours ?? 12} hours. Unblocking removes the approval page
                          for all stations.
                        </p>
                      </div>
                    </>
                  ) : (
                    <>
                    <div className="mt-3 flex flex-wrap gap-1.5">
                      {block.names.map((name) => (
                        <span key={name} className="rounded bg-raised px-2 py-0.5 font-mono text-[11px] text-subtle">
                          0.0.0.0 {name}
                        </span>
                      ))}
                    </div>

                    <div className="mt-3 flex flex-wrap items-center gap-3 text-[11px]">
                      <span className="text-faint">
                        {selectedCount > 0 ? `${selectedCount} selected` : "Select stations to retry"}
                      </span>
                      <button
                        type="button"
                        onClick={() => selectFailed(block)}
                        disabled={inFlight || failed.length === 0}
                        className="text-accent-text hover:text-accent-text disabled:opacity-40"
                      >
                        Select failed ({failed.length})
                      </button>
                      <button
                        type="button"
                        onClick={() => selectAll(block)}
                        disabled={inFlight}
                        className="text-accent-text hover:text-accent-text disabled:opacity-40"
                      >
                        Select all ({Object.keys(block.hosts).length})
                      </button>
                      <button
                        type="button"
                        onClick={() => clearSelection(block.id)}
                        disabled={inFlight || !hasSelection}
                        className="text-subtle hover:text-fg disabled:opacity-40"
                      >
                        Clear
                      </button>
                    </div>

                    <div className="mt-2 grid gap-1.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                      {Object.entries(block.hosts).map(([hostId, host]) => {
                        const checked = selection.has(hostId);
                        return (
                          <div
                            key={hostId}
                            title={host.error ?? undefined}
                            onClick={() => {
                              if (!inFlight) toggleHost(block, hostId);
                            }}
                            className={clsx(
                              "flex items-center gap-2 rounded-md border px-2.5 py-1.5 transition",
                              checked
                                ? "border-accent bg-accent/10"
                                : "border-line bg-app/40 hover:border-line-strong",
                              inFlight ? "cursor-not-allowed opacity-60" : "cursor-pointer",
                            )}
                          >
                            <span
                              className="inline-flex"
                              onClick={(event) => event.stopPropagation()}
                            >
                              <Checkbox
                                checked={checked}
                                disabled={inFlight}
                                onCheckedChange={() => toggleHost(block, hostId)}
                                ariaLabel={`Select ${host.host_name} for ${block.domain}`}
                              />
                            </span>
                            <span className="min-w-0 flex-1 truncate text-[11px] text-muted">
                              {host.host_name}
                            </span>
                            <StatusBadge status={host.status} />
                          </div>
                        );
                      })}
                    </div>
                    </>
                  )
                ) : (
                  <p className="mt-2 text-[11px] text-faint">
                    {passwordLock ? (
                      <>
                        Password lock active on every station ·{" "}
                        {block.names.length} name(s) routed through the approval proxy
                        {proxy ? ` · grants up to ${proxy.grant_hours}h` : ""}
                      </>
                    ) : (
                      <>
                        {failed.length === 0
                          ? `All ${Object.keys(block.hosts).length} PC(s) updated.`
                          : `${failed.length} of ${Object.keys(block.hosts).length} PC(s) need retry.`}
                        {hasSelection ? ` · ${selectedCount} selected` : ""}
                        {failed.length > 0 && autoRetry ? " · auto-retry when online" : ""}
                      </>
                    )}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
