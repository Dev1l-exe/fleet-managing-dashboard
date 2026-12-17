import clsx from "clsx";
import { useState } from "react";

import { CommandDrawer } from "../components/CommandDrawer";
import { HostCard } from "../components/HostCard";
import { HostModal } from "../components/HostModal";
import { Button, EmptyState, PageHeader } from "../components/ui";
import { useFleetStore } from "../store/useFleetStore";
import type { Host } from "../types";
import { resolveHostStatus, sortHostsByName } from "../utils/hosts";

export function Dashboard() {
  const hosts = useFleetStore((state) => state.hosts);
  const statuses = useFleetStore((state) => state.statuses);
  const currentRun = useFleetStore((state) => state.currentRun);
  const selected = useFleetStore((state) => state.selected);
  const toggleSelect = useFleetStore((state) => state.toggleSelect);
  const selectAll = useFleetStore((state) => state.selectAll);
  const selectActive = useFleetStore((state) => state.selectActive);
  const selectHosts = useFleetStore((state) => state.selectHosts);
  const deselectAll = useFleetStore((state) => state.deselectAll);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Host | undefined>(undefined);
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [expandedHosts, setExpandedHosts] = useState<Set<string>>(() => new Set());

  const openAdd = () => {
    setEditing(undefined);
    setModalOpen(true);
  };
  const openEdit = (host: Host) => {
    setEditing(host);
    setModalOpen(true);
  };

  const sortedHosts = sortHostsByName(hosts);
  const availableTags = Array.from(new Set(hosts.flatMap((host) => host.tags))).sort((a, b) =>
    a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" }),
  );
  const activeTags = selectedTags.filter((tag) => availableTags.includes(tag));
  const filtering = activeTags.length > 0;
  const visibleHosts = sortedHosts.filter(
    (host) => !filtering || activeTags.some((tag) => host.tags.includes(tag)),
  );
  const onlineCount = visibleHosts.filter((host) => (statuses[host.id] ?? host.last_status) === "online").length;
  const allExpanded = visibleHosts.length > 0 && visibleHosts.every((host) => expandedHosts.has(host.id));
  const hasExpanded = visibleHosts.some((host) => expandedHosts.has(host.id));

  const toggleTag = (tag: string) => {
    setSelectedTags((current) =>
      current.includes(tag) ? current.filter((item) => item !== tag) : [...current, tag],
    );
  };

  const toggleExpanded = (id: string) => {
    setExpandedHosts((current) => {
      const next = new Set(current);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const expandAll = () =>
    setExpandedHosts((current) => new Set([...current, ...visibleHosts.map((host) => host.id)]));
  const compactAll = () => {
    const visibleIds = new Set(visibleHosts.map((host) => host.id));
    setExpandedHosts((current) => new Set([...current].filter((id) => !visibleIds.has(id))));
  };

  return (
    <div className="space-y-5 pb-64">
      <PageHeader
        title="Host overview"
        description={
          <>
            {visibleHosts.length}
            {filtering ? ` of ${hosts.length}` : ""} registered · {onlineCount} online · {selected.length} selected
          </>
        }
        actions={
          <>
            <Button onClick={selectAll}>Select all</Button>
            <Button onClick={selectActive}>Select active</Button>
            <Button onClick={deselectAll}>Deselect all</Button>
            <Button variant="primary" onClick={openAdd}>
              + Add PC
            </Button>
          </>
        }
      />

      {hosts.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2">
          {availableTags.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="mr-0.5 text-[10px] font-semibold uppercase tracking-wider text-faint">Tags</span>
              <button
                type="button"
                onClick={() => setSelectedTags([])}
                aria-pressed={!filtering}
                className={clsx(
                  "rounded-md border px-2 py-1 text-[11px] transition",
                  !filtering
                    ? "border-accent/60 bg-accent/10 text-accent-text"
                    : "border-line-strong text-muted hover:border-subtle hover:bg-raised",
                )}
              >
                All
              </button>
              {availableTags.map((tag) => {
                const active = activeTags.includes(tag);
                return (
                  <button
                    key={tag}
                    type="button"
                    onClick={() => toggleTag(tag)}
                    aria-pressed={active}
                    className={clsx(
                      "rounded-md border px-2 py-1 text-[11px] transition",
                      active
                        ? "border-accent/60 bg-accent/10 text-accent-text"
                        : "border-line-strong text-muted hover:border-subtle hover:bg-raised",
                    )}
                  >
                    {tag}
                  </button>
                );
              })}
              {filtering ? (
                <button
                  type="button"
                  onClick={() => selectHosts(visibleHosts.map((host) => host.id))}
                  disabled={visibleHosts.length === 0}
                  className="ml-1 rounded-md border border-accent/50 px-2 py-1 text-[11px] font-medium text-accent-text hover:bg-accent/10 disabled:opacity-40"
                >
                  Select shown
                </button>
              ) : null}
            </div>
          ) : null}
          <div className="ml-auto flex items-center gap-1">
            <span className="mr-1 text-[10px] font-semibold uppercase tracking-wider text-faint">Layout</span>
            <Button size="sm" onClick={compactAll} disabled={!hasExpanded}>
              Compact all
            </Button>
            <Button size="sm" onClick={expandAll} disabled={allExpanded}>
              Expand all
            </Button>
          </div>
        </div>
      ) : null}

      {hosts.length === 0 ? (
        <EmptyState
          title="No PCs registered yet."
          description="Add your first Windows target to get started."
          action={
            <Button variant="primary" onClick={openAdd}>
              Add PC
            </Button>
          }
        />
      ) : visibleHosts.length === 0 ? (
        <EmptyState
          title="No PCs match the selected tags."
          description="Clear the tag filter to see all hosts."
          action={<Button onClick={() => setSelectedTags([])}>Clear tag filter</Button>}
        />
      ) : (
        <div className="grid grid-cols-1 items-start gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {visibleHosts.map((host) => (
            <HostCard
              key={host.id}
              host={host}
              status={resolveHostStatus(host, statuses, currentRun)}
              selected={selected.includes(host.id)}
              expanded={expandedHosts.has(host.id)}
              onToggle={() => toggleSelect(host.id)}
              onEdit={() => openEdit(host)}
              onToggleExpanded={() => toggleExpanded(host.id)}
            />
          ))}
        </div>
      )}

      <HostModal open={modalOpen} onOpenChange={setModalOpen} host={editing} />
      <CommandDrawer />
    </div>
  );
}
