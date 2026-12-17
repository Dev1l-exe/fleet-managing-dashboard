import { useEffect } from "react";
import clsx from "clsx";

import { useFleetStore } from "../store/useFleetStore";
import type { BlockCompletion } from "../types";

const SUCCESS_MS = 6000;
const FAILURE_MS = 15000;

function ToastItem({
  item,
  onView,
  onDismiss,
}: {
  item: BlockCompletion;
  onView: () => void;
  onDismiss: (id: string) => void;
}) {
  const failed = item.summary.failed > 0;
  const removing = item.block.action === "remove";
  const title = removing ? "Unblock finished" : "Block finished";

  useEffect(() => {
    const timer = window.setTimeout(() => onDismiss(item.id), failed ? FAILURE_MS : SUCCESS_MS);
    return () => window.clearTimeout(timer);
  }, [failed, item.id, onDismiss]);

  const message = failed
    ? `${item.summary.success} of ${item.summary.total} PC(s) ${removing ? "unblocked" : "blocked"} · ${
        item.summary.failed
      } need retry${item.summary.offline > 0 ? ` (${item.summary.offline} offline)` : ""}.`
    : `${removing ? "Unblocked" : "Blocked"} on ${item.summary.success} of ${item.summary.total} PC(s).`;
  const extra = item.summary.failed_hosts;

  return (
    <div
      className={clsx(
        "pointer-events-auto w-80 rounded-lg border bg-surface/95 p-3 shadow-strong backdrop-blur",
        failed ? "border-warning/45" : "border-success/40",
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate font-mono text-xs font-semibold text-fg">{item.block.domain}</p>
          <p className="mt-0.5 text-[10px] uppercase tracking-wide text-faint">
            {item.reason === "auto" ? "Auto-retry · " : ""}
            {title}
          </p>
        </div>
        <button
          type="button"
          onClick={() => onDismiss(item.id)}
          aria-label="Dismiss notification"
          className="rounded px-1 text-sm leading-none text-faint hover:text-fg"
        >
          ×
        </button>
      </div>
      <p className={clsx("mt-2 text-[11px]", failed ? "text-warning" : "text-success")}>{message}</p>
      {extra.length > 0 ? (
        <p className="mt-1 line-clamp-2 text-[10px] text-subtle">
          {extra.join(", ")}
          {item.summary.failed > extra.length ? ` +${item.summary.failed - extra.length} more` : ""}
        </p>
      ) : null}
      <div className="mt-2 flex items-center justify-end">
        <button
          type="button"
          onClick={() => {
            onView();
            onDismiss(item.id);
          }}
          className="rounded-md border border-line-strong px-2 py-0.5 text-[10px] text-muted hover:border-subtle"
        >
          View blocks
        </button>
      </div>
    </div>
  );
}

export function Toasts({ onOpenBlocks }: { onOpenBlocks: () => void }) {
  const notifications = useFleetStore((state) => state.notifications);
  const dismiss = useFleetStore((state) => state.dismissNotification);

  if (notifications.length === 0) return null;

  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex flex-col gap-2">
      {notifications.map((item) => (
        <ToastItem key={item.id} item={item} onView={onOpenBlocks} onDismiss={dismiss} />
      ))}
    </div>
  );
}
