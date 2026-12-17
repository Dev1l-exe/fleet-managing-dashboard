import { useEffect, useState } from "react";
import clsx from "clsx";

import { api } from "../api/client";
import type { ClientInfo, ThisPcInfo } from "../types";

const COMMAND = ".\\bootstrap-target.bat";

export function ConnectThisPc({
  variant,
  onAdd,
}: {
  variant: "login" | "admin";
  onAdd?: (ip: string) => void;
}) {
  const [open, setOpen] = useState(variant === "admin");
  const [info, setInfo] = useState<ThisPcInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open || info || loading) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    const fetcher = variant === "admin" ? api.thisPc() : api.clientInfo();
    fetcher
      .then((data) => {
        if (cancelled) return;
        setInfo(
          variant === "admin"
            ? (data as ThisPcInfo)
            : ({ ...(data as ClientInfo), existing_host: null } as ThisPcInfo),
        );
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // Intentionally keyed on open/reload only; info/loading guards prevent refetch loops.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, variant, reloadKey]);

  const reload = () => {
    setInfo(null);
    setError(null);
    setLoading(false);
    setReloadKey((value) => value + 1);
  };

  const copyCommand = async () => {
    try {
      await navigator.clipboard.writeText(COMMAND);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable */
    }
  };

  return (
    <div className="overflow-hidden rounded-xl border border-line bg-surface">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left hover:bg-raised"
      >
        <span className="flex items-center gap-2 text-sm font-medium text-fg">
          <svg viewBox="0 0 24 24" className="h-4 w-4 text-accent-text" fill="none" stroke="currentColor" strokeWidth={1.7}>
            <rect x="3" y="4" width="18" height="12" rx="2" />
            <path d="M8 20h8M12 16v4" strokeLinecap="round" />
          </svg>
          Connect this PC
        </span>
        <svg
          viewBox="0 0 24 24"
          className={clsx("h-4 w-4 text-faint transition-transform", open && "rotate-180")}
          fill="none"
          stroke="currentColor"
          strokeWidth={2}
        >
          <path d="M6 9l6 6 6-6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>

      {open ? (
        <div className="space-y-3 border-t border-line px-4 py-4">
          {loading ? <p className="text-xs text-subtle">Detecting this PC...</p> : null}

          {error ? (
            <div className="flex flex-wrap items-center gap-2 text-xs text-danger">
              <span>{error}</span>
              <button type="button" onClick={reload} className="rounded border border-line-strong px-2 py-0.5 text-muted">
                Retry
              </button>
            </div>
          ) : null}

          {info ? (
            <>
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="text-subtle">Detected address</span>
                <code className="rounded bg-surface px-2 py-0.5 font-mono text-accent-text">{info.client_ip}</code>
                {info.is_local ? (
                  <span className="rounded bg-raised px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-subtle">
                    dashboard host
                  </span>
                ) : null}
              </div>
              <p className="text-[11px] text-faint">
                Dashboard server: {info.server_hostname} · {info.server_ip} · SSH port {info.ssh_port}
              </p>

              {variant === "login" ? (
                <>
                  <ol className="list-decimal space-y-1 pl-4 text-xs text-subtle">
                    <li>Download the setup script on that PC and run it; it requests Administrator rights itself.</li>
                    <li>It enables OpenSSH Server and allows TCP {info.ssh_port} through the firewall.</li>
                    <li>Sign in here, open Inventory, and use Connect this PC to add it.</li>
                  </ol>
                  <div className="flex flex-wrap items-center gap-2">
                    <a
                      href={info.bootstrap_url}
                      download
                      className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-accent-fg hover:bg-accent/90"
                    >
                      Download setup script
                    </a>
                    <button
                      type="button"
                      onClick={() => void copyCommand()}
                      className="rounded-md border border-line-strong px-3 py-1.5 text-xs text-muted hover:border-subtle"
                    >
                      {copied ? "Copied" : "Copy command"}
                    </button>
                  </div>
                  <p className="text-[11px] text-faint">
                    After SSHD is reachable, sign in and use <span className="text-muted">Inventory → Connect this PC</span>.
                    A browser cannot enable Windows SSH or read your username by itself.
                  </p>
                </>
              ) : (
                <>
                  {info.existing_host ? (
                    <div className="flex flex-wrap items-center gap-2 text-xs text-success">
                      <span>
                        Already registered as <span className="font-medium">{info.existing_host.display_name}</span>.
                      </span>
                      <span className="text-faint">
                        {info.existing_host.username}@{info.existing_host.host}:{info.existing_host.port}
                      </span>
                      <button type="button" onClick={reload} className="rounded border border-line-strong px-2 py-0.5 text-muted">
                        Refresh
                      </button>
                    </div>
                  ) : (
                    <>
                      <p className="text-xs text-subtle">
                        Enable SSH on this PC first (download and run the script; it elevates itself). Then add it with
                        the Windows username and password you use on that machine.
                      </p>
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => onAdd?.(info.client_ip)}
                          disabled={!onAdd}
                          className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-accent-fg hover:bg-accent/90 disabled:opacity-50"
                        >
                          Add this PC
                        </button>
                        <a
                          href={info.bootstrap_url}
                          download
                          className="rounded-md border border-line-strong px-3 py-1.5 text-xs text-muted hover:border-subtle"
                        >
                          Download setup script
                        </a>
                        <button
                          type="button"
                          onClick={reload}
                          className="rounded-md border border-line-strong px-3 py-1.5 text-xs text-muted hover:border-subtle"
                        >
                          Refresh
                        </button>
                      </div>
                      <p className="text-[11px] text-faint">
                        Wrong address (VPN/proxy)? Override the host/IP in the add dialog before saving.
                      </p>
                    </>
                  )}
                </>
              )}
            </>
          ) : null}

          <details className="text-[11px] text-faint">
            <summary className="cursor-pointer text-subtle">Why do I need to run a script?</summary>
            <p className="mt-1">
              Browsers cannot start services or read the Windows account name. The script turns on OpenSSH Server and its
              firewall rule; the dashboard then connects with the credentials you enter.
            </p>
          </details>
        </div>
      ) : null}
    </div>
  );
}
