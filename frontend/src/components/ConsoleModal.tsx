import * as Dialog from "@radix-ui/react-dialog";
import * as Tabs from "@radix-ui/react-tabs";
import clsx from "clsx";

import { useFleetStore } from "../store/useFleetStore";
import { NodeTerminal } from "./NodeTerminal";
import { StatusBadge } from "./StatusBadge";

export function ConsoleModal() {
  const consoleOpen = useFleetStore((state) => state.consoleOpen);
  const currentRun = useFleetStore((state) => state.currentRun);
  const closeConsole = useFleetStore((state) => state.closeConsole);
  const cancelRun = useFleetStore((state) => state.cancelRun);

  if (!currentRun) return null;

  const successCount = currentRun.nodes.filter((node) => node.status === "success").length;
  const doneCount = currentRun.nodes.filter((node) =>
    ["success", "failed", "timeout", "unreachable", "canceled"].includes(node.status),
  ).length;

  return (
    <Dialog.Root open={consoleOpen} onOpenChange={(open) => (!open ? closeConsole() : undefined)}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-scrim/70 backdrop-blur-sm" />
        <Dialog.Content className="fixed inset-3 z-50 flex flex-col rounded-xl border border-line-strong bg-surface p-4 shadow-strong md:inset-8">
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <Dialog.Title className="text-sm font-semibold text-fg">
              Execution · {currentRun.host_ids.length} host(s)
            </Dialog.Title>
            <StatusBadge status={currentRun.status} />
            <span className="text-xs text-subtle">
              {doneCount}/{currentRun.nodes.length} finished · {successCount} ok
            </span>
            <div className="ml-auto flex items-center gap-2">
              {currentRun.status === "running" ? (
                <button
                  type="button"
                  onClick={() => void cancelRun()}
                  className="rounded-md bg-danger/90 px-3 py-1.5 text-xs font-medium text-white hover:bg-danger"
                >
                  Cancel run
                </button>
              ) : null}
              <Dialog.Close asChild>
                <button
                  type="button"
                  className="rounded-md border border-line-strong px-3 py-1.5 text-xs font-medium text-muted hover:border-subtle"
                >
                  Close
                </button>
              </Dialog.Close>
            </div>
          </div>

          <Tabs.Root
            key={currentRun.id}
            defaultValue={currentRun.nodes[0]?.host_id}
            className="flex min-h-0 flex-1 flex-col"
          >
            <Tabs.List className="mb-2 flex gap-1 overflow-x-auto pb-1">
              {currentRun.nodes.map((node) => (
                <Tabs.Trigger
                  key={node.host_id}
                  value={node.host_id}
                  className={clsx(
                    "flex shrink-0 items-center gap-2 rounded-md border px-3 py-1.5 text-xs font-medium transition",
                    "border-line text-muted hover:border-subtle data-[state=active]:border-accent data-[state=active]:bg-accent/10 data-[state=active]:text-accent-text",
                  )}
                >
                  <span className="max-w-[10rem] truncate">{node.host_name}</span>
                  <span
                    className={clsx("h-1.5 w-1.5 rounded-full", {
                      "bg-faint":
                        node.status === "pending" || node.status === "canceled" || node.status === "unreachable",
                      "bg-warning animate-pulse": node.status === "connecting",
                      "bg-accent animate-pulse": node.status === "running",
                      "bg-success": node.status === "success",
                      "bg-danger": node.status === "failed",
                      "bg-warning": node.status === "timeout",
                    })}
                  />
                  {node.exit_code !== null && node.exit_code !== undefined ? (
                    <span className="text-[10px] text-faint">exit {node.exit_code}</span>
                  ) : null}
                </Tabs.Trigger>
              ))}
            </Tabs.List>

            {currentRun.nodes.map((node) => (
              <Tabs.Content key={node.host_id} value={node.host_id} className="min-h-0 flex-1 outline-none">
                <div className="flex h-full min-h-0 flex-col gap-2">
                  {node.error ? (
                    <p className="rounded border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">
                      {node.error}
                    </p>
                  ) : null}
                  <div className="min-h-0 flex-1">
                    <NodeTerminal key={node.host_id} hostId={node.host_id} />
                  </div>
                  <p className="text-[11px] text-faint">
                    duration: {node.duration_ms != null ? `${node.duration_ms} ms` : "—"}
                    {node.ended_at ? ` · ended ${new Date(node.ended_at).toLocaleTimeString()}` : ""}
                  </p>
                </div>
              </Tabs.Content>
            ))}
          </Tabs.Root>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
