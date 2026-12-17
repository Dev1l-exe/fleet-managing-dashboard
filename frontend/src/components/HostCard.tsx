import { useState } from "react";
import clsx from "clsx";

import { useFleetStore } from "../store/useFleetStore";
import type { Host, TestResult } from "../types";
import { isScreenReady, screenActionHint } from "../utils/screen";
import { Checkbox } from "./Checkbox";
import { ChevronIcon } from "./ChevronIcon";
import { StatusBadge } from "./StatusBadge";

function PencilIcon() {
  return (
    <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.6}>
      <path d="M4 16h3l9-9a2 2 0 10-3-3l-9 9v3z" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function ScreenIcon() {
  return (
    <svg viewBox="0 0 20 20" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={1.6}>
      <rect x="2.5" y="3.5" width="15" height="10" rx="1.5" />
      <path d="M7 16.5h6M10 13.5v3" strokeLinecap="round" />
    </svg>
  );
}

function formatLastSeen(value?: string | null): string {
  if (!value) return "never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "unknown";
  return date.toLocaleString();
}

export function HostCard({
  host,
  status,
  selected,
  expanded,
  onToggle,
  onEdit,
  onToggleExpanded,
}: {
  host: Host;
  status: string;
  selected: boolean;
  expanded: boolean;
  onToggle: () => void;
  onEdit: () => void;
  onToggleExpanded: () => void;
}) {
  const testHost = useFleetStore((state) => state.testHost);
  const openScreen = useFleetStore((state) => state.openScreen);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const screenReady = isScreenReady(host);
  const screenHint = screenActionHint(host);

  const runTest = async () => {
    setTesting(true);
    setResult(null);
    try {
      setResult(await testHost(host.id));
    } catch (error) {
      setResult({ ok: false, error: error instanceof Error ? error.message : String(error) });
    } finally {
      setTesting(false);
    }
  };

  return (
    <article
      className={clsx(
        "rounded-xl border bg-surface transition",
        selected ? "border-accent ring-1 ring-accent/60" : "border-line hover:border-line-strong",
        expanded ? "flex flex-col gap-3 p-4" : "flex flex-col gap-2.5 p-4",
      )}
    >
      {expanded ? (
        <>
          <div className="flex items-start justify-between gap-2">
            <Checkbox checked={selected} onCheckedChange={onToggle} ariaLabel={`Select ${host.display_name}`} />
            <div className="flex items-center gap-1.5">
              <StatusBadge status={status} />
              <button
                type="button"
                onClick={onToggleExpanded}
                aria-expanded={true}
                aria-label={`Hide details for ${host.display_name}`}
                title="Hide details"
                className="rounded-md p-1 text-subtle hover:bg-raised hover:text-fg"
              >
                <ChevronIcon up />
              </button>
            </div>
          </div>

          <div>
            <h3 className="truncate text-base font-semibold text-fg" title={host.display_name}>
              {host.display_name}
            </h3>
            <p className="mt-0.5 font-mono text-xs text-subtle">
              {host.host}:{host.port}
            </p>
            <p className="text-xs text-faint">{host.username}</p>
          </div>

          {host.notes ? <p className="line-clamp-2 text-xs text-subtle">{host.notes}</p> : null}

          {host.tags.length > 0 ? (
            <div className="flex flex-wrap gap-1">
              {host.tags.map((tag) => (
                <span key={tag} className="rounded bg-raised px-2 py-0.5 text-[11px] text-muted">
                  {tag}
                </span>
              ))}
            </div>
          ) : null}

          <p className="text-[11px] text-faint">Last seen: {formatLastSeen(host.last_seen_at)}</p>

          <div className="mt-auto flex items-center gap-2">
            <button
              type="button"
              onClick={runTest}
              disabled={testing}
              className="rounded-md bg-raised px-2.5 py-1 text-xs font-medium text-fg hover:bg-line-strong disabled:opacity-50"
            >
              {testing ? "Testing..." : "Test"}
            </button>
            <span title={screenHint} className="inline-flex">
              <button
                type="button"
                onClick={() => openScreen(host.id)}
                disabled={!screenReady}
                aria-label={`View screen of ${host.display_name}`}
                className={clsx(
                  "inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs font-medium",
                  screenReady
                    ? "border-accent/50 text-accent-text hover:border-accent"
                    : "cursor-not-allowed border-line text-faint",
                )}
              >
                <ScreenIcon /> View screen
              </button>
            </span>
            <button
              type="button"
              onClick={onEdit}
              className="ml-auto inline-flex items-center gap-1 rounded-md border border-line-strong px-2.5 py-1 text-xs font-medium text-muted hover:border-subtle"
            >
              <PencilIcon /> Edit
            </button>
          </div>

          {!screenReady ? <p className="text-[11px] text-faint">{screenHint}</p> : null}

          {result ? (
            <p className={clsx("text-[11px]", result.ok ? "text-success" : "text-danger")}>
              {result.ok
                ? `OK · ${result.hostname ?? ""} ${result.is_admin ? "(admin)" : "(standard)"}`
                : result.error ?? "Connection failed"}
            </p>
          ) : null}
        </>
      ) : (
        <>
          <div className="flex min-w-0 items-center gap-3">
            <Checkbox checked={selected} onCheckedChange={onToggle} ariaLabel={`Select ${host.display_name}`} />
            <h3 className="min-w-0 flex-1 truncate text-base font-semibold text-fg" title={host.display_name}>
              {host.display_name}
            </h3>
            <StatusBadge status={status} />
          </div>
          <div className="flex items-center justify-between gap-2 border-t border-line/70 pt-2">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onEdit}
                className="inline-flex items-center gap-1 rounded-md border border-line-strong px-2.5 py-1 text-xs font-medium text-muted hover:border-subtle"
              >
                <PencilIcon /> Edit
              </button>
              <span title={screenHint} className="inline-flex">
                <button
                  type="button"
                  onClick={() => openScreen(host.id)}
                  disabled={!screenReady}
                  aria-label={`View screen of ${host.display_name}`}
                  className={clsx(
                    "rounded-md border p-1.5",
                    screenReady
                      ? "border-accent/50 text-accent-text hover:border-accent"
                      : "cursor-not-allowed border-line text-faint",
                  )}
                >
                  <ScreenIcon />
                </button>
              </span>
            </div>
            <button
              type="button"
              onClick={onToggleExpanded}
              aria-expanded={false}
              aria-label={`Show details for ${host.display_name}`}
              title="Show details"
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-subtle hover:bg-raised hover:text-fg"
            >
              Details <ChevronIcon />
            </button>
          </div>
        </>
      )}
    </article>
  );
}
