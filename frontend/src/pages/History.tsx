import { useEffect, useState } from "react";

import { api } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";
import { Alert, Button, PageHeader, TableShell } from "../components/ui";
import { useFleetStore } from "../store/useFleetStore";
import type { Run } from "../types";

export function History() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [loading, setLoading] = useState(true);
  const [clearing, setClearing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const setCurrentRun = useFleetStore((state) => state.setCurrentRun);
  const openConsole = useFleetStore((state) => state.openConsole);

  const refresh = async () => {
    setRuns(await api.listRuns());
  };

  useEffect(() => {
    let active = true;
    refresh()
      .then(() => {
        if (active) setError(null);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const view = (run: Run) => {
    setCurrentRun(run);
    openConsole();
  };

  const clearHistory = async () => {
    if (!window.confirm("Clear all finished execution history? Active runs are kept. This cannot be undone.")) {
      return;
    }
    setClearing(true);
    setError(null);
    setMessage(null);
    try {
      const result = await api.clearRuns();
      await refresh();
      setMessage(result.deleted === 0 ? "Nothing to clear; active runs were kept." : `Cleared ${result.deleted} run(s).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setClearing(false);
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Execution history"
        description={`${runs.length} run(s) recorded`}
        actions={
          <Button
            variant="danger"
            onClick={() => void clearHistory()}
            disabled={loading || clearing || runs.length === 0}
          >
            {clearing ? "Clearing..." : "Clear history"}
          </Button>
        }
      />

      {message ? <Alert tone="info">{message}</Alert> : null}
      {error ? <Alert tone="danger">{error}</Alert> : null}

      <TableShell>
        <table className="min-w-full divide-y divide-line text-sm">
          <thead className="bg-raised/70 text-left text-xs uppercase tracking-wide text-faint">
            <tr>
              <th className="px-4 py-3">When</th>
              <th className="px-4 py-3">Status</th>
              <th className="px-4 py-3">Hosts</th>
              <th className="px-4 py-3">Shell</th>
              <th className="px-4 py-3">Script</th>
              <th className="px-4 py-3 text-right">View</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {loading ? (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-xs text-faint">
                  Loading...
                </td>
              </tr>
            ) : runs.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-xs text-faint">
                  No runs yet.
                </td>
              </tr>
            ) : (
              runs.map((run) => (
                <tr key={run.id} className="hover:bg-raised">
                  <td className="px-4 py-3 text-xs text-subtle">{new Date(run.created_at).toLocaleString()}</td>
                  <td className="px-4 py-3">
                    <StatusBadge status={run.status} />
                  </td>
                  <td className="px-4 py-3 text-xs text-muted">{run.host_ids.length}</td>
                  <td className="px-4 py-3 text-xs text-subtle">{run.shell}</td>
                  <td className="max-w-md truncate px-4 py-3 font-mono text-xs text-subtle" title={run.script}>
                    {run.script}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <button
                      type="button"
                      onClick={() => view(run)}
                      className="rounded-md border border-line-strong px-2 py-1 text-xs text-muted hover:border-subtle"
                    >
                      Open
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </TableShell>
    </div>
  );
}
