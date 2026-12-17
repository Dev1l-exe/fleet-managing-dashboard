import clsx from "clsx";

const STYLES: Record<string, { label: string; dot: string; text: string }> = {
  online: { label: "Online", dot: "bg-success", text: "text-success" },
  offline: { label: "Offline", dot: "bg-faint", text: "text-subtle" },
  unknown: { label: "Unknown", dot: "bg-faint", text: "text-subtle" },
  connecting: { label: "Connecting", dot: "bg-warning animate-pulse", text: "text-warning" },
  busy: { label: "Busy", dot: "bg-warning animate-pulse", text: "text-warning" },
  running: { label: "Running", dot: "bg-accent animate-pulse", text: "text-accent-text" },
  success: { label: "Success", dot: "bg-success", text: "text-success" },
  partial: { label: "Partial", dot: "bg-warning", text: "text-warning" },
  failed: { label: "Failed", dot: "bg-danger", text: "text-danger" },
  error: { label: "Error", dot: "bg-danger", text: "text-danger" },
  timeout: { label: "Timeout", dot: "bg-warning", text: "text-warning" },
  unreachable: { label: "Unreachable", dot: "bg-faint", text: "text-subtle" },
  canceled: { label: "Canceled", dot: "bg-faint", text: "text-subtle" },
  pending: { label: "Pending", dot: "bg-faint", text: "text-subtle" },
};

export function StatusBadge({
  status,
  size = "md",
}: {
  status: string;
  size?: "sm" | "md";
}) {
  const style = STYLES[status] ?? STYLES.unknown;
  return (
    <span
      className={clsx(
        "inline-flex shrink-0 items-center rounded-full border border-line-strong/70 bg-raised/70 font-medium",
        size === "sm" ? "gap-1 px-2 py-0.5 text-[10px]" : "gap-1.5 px-2.5 py-1 text-xs",
        style.text,
      )}
    >
      <span className={clsx("rounded-full", size === "sm" ? "h-1.5 w-1.5" : "h-2 w-2", style.dot)} />
      {style.label}
    </span>
  );
}
