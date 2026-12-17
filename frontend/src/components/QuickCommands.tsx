import { useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import clsx from "clsx";

import { DEFAULT_QUICK_COMMANDS, effectiveQuickCommands, newQuickCommandId } from "../data/quickCommands";
import { useFleetStore } from "../store/useFleetStore";
import type { ExecShell, QuickCommand } from "../types";

const inputClass =
  "w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent";

function commandButtonClass(command: QuickCommand): string {
  return clsx(
    "max-w-[9rem] truncate rounded-md border px-2 py-1 text-[11px] transition",
    command.danger
      ? "border-danger/40 text-danger hover:bg-danger/10"
      : "border-line-strong text-fg hover:border-subtle hover:bg-raised",
  );
}

export function QuickCommands({ onInsert }: { onInsert: (command: QuickCommand) => void }) {
  const settings = useFleetStore((state) => state.settings);
  const saveQuickCommands = useFleetStore((state) => state.saveQuickCommands);

  const commands = effectiveQuickCommands(settings?.quick_commands);
  const pinned = commands.filter((command) => command.pinned);

  const [menuOpen, setMenuOpen] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const handleClick = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", handleClick);
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleClick);
      document.removeEventListener("keydown", handleKey);
    };
  }, [menuOpen]);

  const openEditor = () => {
    if (!settings) return;
    setMenuOpen(false);
    setEditorOpen(true);
  };

  return (
    <>
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <span className="mr-0.5 text-[10px] font-semibold uppercase tracking-wider text-faint">Quick</span>
        {pinned.map((command) => (
          <button
            key={command.id}
            type="button"
            onClick={() => onInsert(command)}
            title={`${command.label} — paste into the command box`}
            className={commandButtonClass(command)}
          >
            {command.label}
          </button>
        ))}

        <div className="relative" ref={menuRef}>
          <button
            type="button"
            onClick={() => setMenuOpen((value) => !value)}
            className="rounded-md border border-line-strong px-2 py-1 text-[11px] text-muted hover:border-subtle hover:bg-raised"
          >
            More ▾
          </button>
          {menuOpen ? (
            <div className="absolute bottom-full left-0 z-40 mb-1 max-h-80 w-72 overflow-y-auto rounded-lg border border-line-strong bg-surface p-1 shadow-strong">
              <p className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-faint">
                Paste a command
              </p>
              {commands.length === 0 ? (
                <p className="px-2 py-2 text-xs text-subtle">No commands. Add one with Edit.</p>
              ) : null}
              {commands.map((command) => (
                <button
                  key={command.id}
                  type="button"
                  onClick={() => {
                    onInsert(command);
                    setMenuOpen(false);
                  }}
                  title={`${command.label} — paste into the command box`}
                  className={clsx(
                    "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-raised",
                    command.danger ? "text-danger" : "text-fg",
                  )}
                >
                  <span className="truncate">{command.label}</span>
                  <span className="ml-auto shrink-0 text-[10px] uppercase tracking-wide text-faint">
                    {command.shell === "inherit" ? "default" : command.shell}
                  </span>
                </button>
              ))}
              <div className="mt-1 border-t border-line p-1">
                <button
                  type="button"
                  onClick={openEditor}
                  disabled={!settings}
                  className="w-full rounded-md px-2 py-1.5 text-left text-xs text-accent-text hover:bg-raised disabled:opacity-50"
                >
                  Edit commands...
                </button>
              </div>
            </div>
          ) : null}
        </div>

        <button
          type="button"
          onClick={openEditor}
          disabled={!settings}
          title={settings ? "Edit quick commands" : "Settings are still loading"}
          className="rounded-md border border-line-strong px-2 py-1 text-[11px] text-muted hover:border-subtle hover:bg-raised disabled:opacity-50"
        >
          Edit
        </button>
        <span className="ml-1 text-[11px] text-faint">Click to paste. Run to execute.</span>
      </div>

      <QuickCommandEditor open={editorOpen} onOpenChange={setEditorOpen} initial={commands} onSave={saveQuickCommands} />
    </>
  );
}

function QuickCommandEditor({
  open,
  onOpenChange,
  initial,
  onSave,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  initial: QuickCommand[];
  onSave: (commands: QuickCommand[]) => Promise<void>;
}) {
  const [draft, setDraft] = useState<QuickCommand[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setDraft(initial.map((command) => ({ ...command })));
    setError(null);
  }, [open, initial]);

  const update = (id: string, patch: Partial<QuickCommand>) => {
    setDraft((current) => current.map((command) => (command.id === id ? { ...command, ...patch } : command)));
  };

  const move = (index: number, delta: number) => {
    setDraft((current) => {
      const target = index + delta;
      if (target < 0 || target >= current.length) return current;
      const next = [...current];
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
  };

  const addCommand = () => {
    setDraft((current) => [
      ...current,
      {
        id: newQuickCommandId(),
        label: "New command",
        script: "",
        shell: "powershell",
        pinned: false,
        placeholder: "",
        danger: false,
      },
    ]);
  };

  const resetDefaults = () => {
    setDraft(DEFAULT_QUICK_COMMANDS.map((command) => ({ ...command })));
    setError(null);
  };

  const invalid = draft.some((command) => !command.label.trim() || !command.script.trim());

  const handleSave = async () => {
    if (invalid) {
      setError("Every command needs a label and a script.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onSave(
        draft.map((command) => ({
          ...command,
          label: command.label.trim(),
          placeholder: command.placeholder?.trim() ? command.placeholder.trim() : null,
          danger: Boolean(command.danger),
        })),
      );
      onOpenChange(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-scrim/70 backdrop-blur-sm" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 max-h-[90vh] w-[min(780px,94vw)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border border-line-strong bg-surface p-5 shadow-strong">
          <Dialog.Title className="text-lg font-semibold text-fg">Quick commands</Dialog.Title>
          <Dialog.Description className="mt-1 text-xs text-subtle">
            These buttons paste their command into the command box. They never run automatically — review the text,
            then press <span className="font-medium text-muted">Run on selected</span>.
          </Dialog.Description>

          <div className="mt-4 space-y-3">
            {draft.length === 0 ? (
              <p className="rounded border border-line bg-raised px-3 py-4 text-xs text-subtle">
                No quick commands. Add one, or reset to the built-in defaults.
              </p>
            ) : null}

            {draft.map((command, index) => (
              <div key={command.id} className="rounded-lg border border-line bg-raised p-3">
                <div className="flex flex-wrap items-end gap-2">
                  <label className="min-w-[12rem] flex-1 text-[11px] text-subtle">
                    Label
                    <input
                      className={inputClass}
                      maxLength={60}
                      value={command.label}
                      onChange={(event) => update(command.id, { label: event.target.value })}
                    />
                  </label>
                  <label className="w-36 text-[11px] text-subtle">
                    Shell
                    <select
                      className={inputClass}
                      value={command.shell}
                      onChange={(event) => update(command.id, { shell: event.target.value as ExecShell })}
                    >
                      <option value="inherit">Default</option>
                      <option value="powershell">PowerShell</option>
                      <option value="cmd">CMD</option>
                    </select>
                  </label>
                  <label className="flex items-center gap-1.5 pb-1.5 text-[11px] text-muted" title="Show as a button on the quick bar">
                    <input
                      type="checkbox"
                      checked={command.pinned}
                      onChange={(event) => update(command.id, { pinned: event.target.checked })}
                    />
                    On bar
                  </label>
                  <label className="flex items-center gap-1.5 pb-1.5 text-[11px] text-muted" title="Tint this command red">
                    <input
                      type="checkbox"
                      checked={Boolean(command.danger)}
                      onChange={(event) => update(command.id, { danger: event.target.checked })}
                    />
                    Destructive
                  </label>
                  <div className="flex gap-1 pb-0.5">
                    <button
                      type="button"
                      onClick={() => move(index, -1)}
                      disabled={index === 0}
                      className="rounded border border-line-strong px-2 py-1 text-[11px] text-muted hover:border-subtle disabled:opacity-40"
                    >
                      Up
                    </button>
                    <button
                      type="button"
                      onClick={() => move(index, 1)}
                      disabled={index === draft.length - 1}
                      className="rounded border border-line-strong px-2 py-1 text-[11px] text-muted hover:border-subtle disabled:opacity-40"
                    >
                      Down
                    </button>
                    <button
                      type="button"
                      onClick={() => setDraft((current) => current.filter((item) => item.id !== command.id))}
                      className="rounded border border-danger/40 px-2 py-1 text-[11px] text-danger hover:border-danger"
                    >
                      Delete
                    </button>
                  </div>
                </div>

                <label className="mt-2 block text-[11px] text-subtle">
                  Command
                  <textarea
                    className={clsx(inputClass, "mt-0 resize-y font-mono")}
                    rows={4}
                    spellCheck={false}
                    value={command.script}
                    onChange={(event) => update(command.id, { script: event.target.value })}
                  />
                </label>
                <label className="mt-2 block text-[11px] text-subtle">
                  Select after paste (optional)
                  <input
                    className={clsx(inputClass, "mt-0 font-mono")}
                    value={command.placeholder ?? ""}
                    onChange={(event) => update(command.id, { placeholder: event.target.value })}
                    placeholder="e.g. TYPE YOUR MESSAGE"
                  />
                </label>
              </div>
            ))}
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={addCommand}
              className="rounded-md border border-line-strong px-3 py-1.5 text-xs text-fg hover:border-subtle"
            >
              + Add command
            </button>
            <button
              type="button"
              onClick={resetDefaults}
              className="rounded-md border border-line-strong px-3 py-1.5 text-xs text-warning hover:border-warning"
            >
              Reset to defaults
            </button>
            {invalid ? <span className="text-[11px] text-danger">Every command needs a label and a script.</span> : null}
          </div>

          {error ? (
            <p className="mt-3 rounded border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">{error}</p>
          ) : null}

          <div className="mt-5 flex justify-end gap-2">
            <Dialog.Close asChild>
              <button
                type="button"
                className="rounded-md border border-line-strong px-4 py-2 text-sm text-muted hover:border-subtle"
              >
                Cancel
              </button>
            </Dialog.Close>
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saving || invalid}
              className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-accent-fg hover:bg-accent/90 disabled:opacity-50"
            >
              {saving ? "Saving..." : "Save commands"}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
