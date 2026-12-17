import type { Host, Run } from "../types";

export function sortHostsByName<T extends Pick<Host, "display_name">>(hosts: T[]): T[] {
  return [...hosts].sort((a, b) =>
    a.display_name.localeCompare(b.display_name, undefined, { numeric: true, sensitivity: "base" }),
  );
}

/**
 * Host connectivity comes from health probes and `host:status` events. While a run
 * is active, surface that run's per-host progress instead of the stale connection
 * status; once the run finishes, fall back to connectivity.
 */
export function resolveHostStatus(
  host: Host,
  statuses: Record<string, string>,
  currentRun: Run | null,
): string {
  if (currentRun?.status === "running") {
    const node = currentRun.nodes.find((item) => item.host_id === host.id);
    if (node && (node.status === "pending" || node.status === "connecting" || node.status === "running")) {
      return node.status;
    }
  }
  return statuses[host.id] ?? host.last_status ?? "unknown";
}
