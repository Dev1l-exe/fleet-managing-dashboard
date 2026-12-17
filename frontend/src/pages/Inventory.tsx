import { useEffect, useState } from "react";
import clsx from "clsx";

import { ConnectThisPc } from "../components/ConnectThisPc";
import { HostModal } from "../components/HostModal";
import { StatusBadge } from "../components/StatusBadge";
import { Button, PageHeader, TableShell } from "../components/ui";
import { useFleetStore } from "../store/useFleetStore";
import type { Host } from "../types";
import { sortHostsByName } from "../utils/hosts";
import { isScreenReady, screenActionHint } from "../utils/screen";

export function Inventory() {
  const hosts = useFleetStore((state) => state.hosts);
  const statuses = useFleetStore((state) => state.statuses);
  const deleteHost = useFleetStore((state) => state.deleteHost);
  const testHost = useFleetStore((state) => state.testHost);
  const openScreen = useFleetStore((state) => state.openScreen);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Host | undefined>(undefined);
  const [prefill, setPrefill] = useState<{ host?: string; display_name?: string } | undefined>(undefined);
  const [connectOpen, setConnectOpen] = useState(
    () => new URLSearchParams(window.location.search).get("connect") === "this-pc",
  );
  const [busyId, setBusyId] = useState<string | null>(null);
  const [message, setMessage] = useState<{ id: string; ok: boolean; text: string } | null>(null);

  const sortedHosts = sortHostsByName(hosts);

  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.get("connect") === "this-pc") {
      url.searchParams.delete("connect");
      window.history.replaceState({}, "", url.toString());
    }
  }, []);

  const openAdd = () => {
    setEditing(undefined);
    setPrefill(undefined);
    setModalOpen(true);
  };
  const openEdit = (host: Host) => {
    setEditing(host);
    setPrefill(undefined);
    setModalOpen(true);
  };
  const handleConnectAdd = (ip: string) => {
    setEditing(undefined);
    setPrefill({ host: ip, display_name: `PC ${ip}` });
    setModalOpen(true);
  };

  const handleDelete = async (host: Host) => {
    if (!window.confirm(`Remove ${host.display_name} from the inventory?`)) return;
    await deleteHost(host.id);
  };

  const handleTest = async (host: Host) => {
    setBusyId(host.id);
    setMessage(null);
    try {
      const result = await testHost(host.id);
      setMessage({
        id: host.id,
        ok: result.ok,
        text: result.ok
          ? `OK · ${result.hostname ?? ""} ${result.is_admin ? "(admin)" : "(standard)"}`
          : result.error ?? "Connection failed",
      });
    } catch (error) {
      setMessage({ id: host.id, ok: false, text: error instanceof Error ? error.message : String(error) });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Machine inventory"
        description={`${hosts.length} machines`}
        actions={
          <>
            <Button onClick={() => setConnectOpen((value) => !value)}>Connect this PC</Button>
            <Button variant="primary" onClick={openAdd}>
              + Add PC
            </Button>
          </>
        }
      />

      {connectOpen ? <ConnectThisPc variant="admin" onAdd={handleConnectAdd} /> : null}

      <TableShell>
        <table className="min-w-full divide-y divide-line text-sm">
          <thead className="bg-raised/70 text-left text-xs uppercase tracking-wide text-faint">
            <tr>
              <th className="px-4 py-3">Name</th>
              <th className="px-4 py-3">Address</th>
              <th className="px-4 py-3">User</th>
              <th className="px-4 py-3">Auth</th>
              <th className="px-4 py-3">Shell</th>
              <th className="px-4 py-3">Status</th>
              <th className="px-4 py-3 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {hosts.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-center text-xs text-faint">
                  No machines registered.
                </td>
              </tr>
            ) : (
              sortedHosts.map((host) => {
                const status = statuses[host.id] ?? host.last_status ?? "unknown";
                const screenReady = isScreenReady(host);
                return (
                  <tr key={host.id} className="hover:bg-raised">
                    <td className="px-4 py-3">
                      <div className="font-medium text-fg">{host.display_name}</div>
                      {host.notes ? <div className="text-[11px] text-faint">{host.notes}</div> : null}
                      {message && message.id === host.id ? (
                        <div className={message.ok ? "text-[11px] text-success" : "text-[11px] text-danger"}>
                          {message.text}
                        </div>
                      ) : null}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-subtle">
                      {host.host}:{host.port}
                    </td>
                    <td className="px-4 py-3 text-muted">{host.username}</td>
                    <td className="px-4 py-3 text-xs text-subtle">
                      {host.auth_type}
                      {host.auth_type === "password" ? (host.has_password ? " ✓" : " (missing)") : host.key_path ? " (key)" : " (missing)"}
                    </td>
                    <td className="px-4 py-3 text-xs text-subtle">{host.shell}</td>
                    <td className="px-4 py-3">
                      <StatusBadge status={status} />
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex justify-end gap-2">
                        <span title={screenActionHint(host)} className="inline-flex">
                          <button
                            type="button"
                            onClick={() => openScreen(host.id)}
                            disabled={!screenReady}
                            className={clsx(
                              "rounded-md border px-2 py-1 text-xs",
                              screenReady
                                ? "border-accent/50 text-accent-text hover:border-accent"
                                : "cursor-not-allowed border-line text-faint",
                            )}
                          >
                            Screen
                          </button>
                        </span>
                        <button
                          type="button"
                          onClick={() => void handleTest(host)}
                          disabled={busyId === host.id}
                          className="rounded border border-line-strong px-2 py-1 text-xs text-muted hover:border-subtle disabled:opacity-50"
                        >
                          {busyId === host.id ? "..." : "Test"}
                        </button>
                        <button
                          type="button"
                          onClick={() => openEdit(host)}
                          className="rounded border border-line-strong px-2 py-1 text-xs text-muted hover:border-subtle"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDelete(host)}
                          className="rounded border border-danger/40 px-2 py-1 text-xs text-danger hover:border-danger"
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </TableShell>

      <HostModal open={modalOpen} onOpenChange={setModalOpen} host={editing} prefill={prefill} />
    </div>
  );
}
