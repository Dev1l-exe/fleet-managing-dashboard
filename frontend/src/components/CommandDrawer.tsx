import { useRef, useState } from "react";
import clsx from "clsx";

import { useFleetStore } from "../store/useFleetStore";
import type { ExecMode, ExecShell, QuickCommand } from "../types";
import { sortHostsByName } from "../utils/hosts";
import { QuickCommands } from "./QuickCommands";

const DEFAULT_SCRIPT = "hostname\nGet-Date";

const inputClass =
  "w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs text-fg outline-none focus:border-accent";

export function CommandDrawer() {
  const selected = useFleetStore((state) => state.selected);
  const hosts = useFleetStore((state) => state.hosts);
  const settings = useFleetStore((state) => state.settings);
  const runCommand = useFleetStore((state) => state.runCommand);
  const loading = useFleetStore((state) => state.loading);
  const error = useFleetStore((state) => state.error);
  const deselectAll = useFleetStore((state) => state.deselectAll);

  const [script, setScript] = useState(DEFAULT_SCRIPT);
  const [shell, setShell] = useState<ExecShell>("inherit");
  const [mode, setMode] = useState<ExecMode>("parallel");
  const [concurrency, setConcurrency] = useState("");
  const [timeoutSeconds, setTimeoutSeconds] = useState("");
  const [retries, setRetries] = useState(0);
  const [expanded, setExpanded] = useState(true);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const userEdited = useRef(false);

  if (selected.length === 0) return null;

  const selectedHosts = sortHostsByName(hosts.filter((host) => selected.includes(host.id)));

  const submit = async () => {
    if (!script.trim()) return;
    await runCommand({
      host_ids: selected,
      script,
      shell,
      mode,
      concurrency: concurrency ? Number(concurrency) : undefined,
      timeout_seconds: timeoutSeconds ? Number(timeoutSeconds) : undefined,
      retries,
    });
  };

  const insertQuickCommand = (command: QuickCommand) => {
    setExpanded(true);
    setShell(command.shell);

    if (!userEdited.current && script === DEFAULT_SCRIPT) {
      setScript(command.script);
      requestAnimationFrame(() => {
        const node = textareaRef.current;
        if (!node) return;
        node.focus();
        const placeholder = command.placeholder;
        const at = placeholder ? command.script.indexOf(placeholder) : -1;
        if (placeholder && at >= 0) node.setSelectionRange(at, at + placeholder.length);
        else node.setSelectionRange(command.script.length, command.script.length);
      });
      return;
    }

    const node = textareaRef.current;
    const start = node?.selectionStart ?? script.length;
    const end = node?.selectionEnd ?? script.length;
    const prefix = start > 0 && !script.slice(0, start).endsWith("\n") ? "\n" : "";
    const suffix = end < script.length && !script.slice(end).startsWith("\n") ? "\n" : "";
    const insertion = `${prefix}${command.script}${suffix}`;
    const next = script.slice(0, start) + insertion + script.slice(end);
    setScript(next);

    requestAnimationFrame(() => {
      const target = textareaRef.current;
      if (!target) return;
      target.focus();
      const placeholder = command.placeholder;
      const at = placeholder ? insertion.indexOf(placeholder) : -1;
      if (placeholder && at >= 0) {
        const offset = start + at;
        target.setSelectionRange(offset, offset + placeholder.length);
      } else {
        const caret = start + insertion.length;
        target.setSelectionRange(caret, caret);
      }
    });
  };

  const clearScript = () => {
    userEdited.current = true;
    setScript("");
    requestAnimationFrame(() => textareaRef.current?.focus());
  };

  return (
    <div className="fixed inset-x-0 bottom-0 z-30 border-t border-line-strong bg-surface/95 shadow-strong backdrop-blur">
      <div className="mx-auto max-w-7xl px-4 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm font-semibold text-fg">{selected.length} selected</span>
          <div className="flex max-w-md flex-wrap gap-1 overflow-hidden">
            {selectedHosts.slice(0, 6).map((host) => (
              <span key={host.id} className="rounded bg-raised px-2 py-0.5 text-[11px] text-muted">
                {host.display_name}
              </span>
            ))}
            {selectedHosts.length > 6 ? (
              <span className="text-[11px] text-faint">+{selectedHosts.length - 6} more</span>
            ) : null}
          </div>
          <div className="ml-auto flex items-center gap-2">
            <button
              type="button"
              onClick={deselectAll}
              className="rounded-md px-2.5 py-1 text-xs text-subtle hover:text-fg"
            >
              Deselect all
            </button>
            <button
              type="button"
              onClick={() => setExpanded((value) => !value)}
              className="rounded-md border border-line-strong px-2.5 py-1 text-xs text-muted hover:border-subtle"
            >
              {expanded ? "Collapse" : "Expand"}
            </button>
            <button
              type="button"
              onClick={() => void submit()}
              disabled={loading || !script.trim()}
              className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-accent-fg hover:bg-accent/90 disabled:opacity-50"
            >
              {loading ? "Starting..." : "Run on selected"}
            </button>
          </div>
        </div>

        <QuickCommands onInsert={insertQuickCommand} />

        {expanded ? (
          <div className="mt-3 grid gap-3 lg:grid-cols-[1fr_220px]">
            <div className="relative">
              <textarea
                ref={textareaRef}
                value={script}
                onChange={(event) => {
                  userEdited.current = true;
                  setScript(event.target.value);
                }}
                spellCheck={false}
                rows={4}
                placeholder="PowerShell or CMD commands..."
                className="w-full resize-y rounded-md border border-line-strong bg-app p-3 pr-16 font-mono text-xs text-fg outline-none focus:border-accent"
              />
              <button
                type="button"
                onClick={clearScript}
                disabled={script.length === 0}
                title="Clear the command box"
                aria-label="Clear command"
                className="absolute right-2 top-2 rounded-md border border-line-strong bg-raised/90 px-2 py-0.5 text-[11px] text-muted hover:border-subtle hover:text-fg disabled:opacity-40"
              >
                Clear
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2 lg:grid-cols-1">
              <label className="text-[11px] text-subtle">
                Shell
                <select className={inputClass} value={shell} onChange={(e) => setShell(e.target.value as ExecShell)}>
                  <option value="inherit">Default ({settings?.default_shell ?? "powershell"})</option>
                  <option value="powershell">PowerShell</option>
                  <option value="cmd">CMD</option>
                </select>
              </label>
              <label className="text-[11px] text-subtle">
                Mode
                <select className={inputClass} value={mode} onChange={(e) => setMode(e.target.value as ExecMode)}>
                  <option value="parallel">Parallel</option>
                  <option value="sequential">Sequential</option>
                </select>
              </label>
              <label className="text-[11px] text-subtle">
                Concurrency
                <input
                  className={inputClass}
                  type="number"
                  min={1}
                  placeholder={String(settings?.default_concurrency ?? 8)}
                  value={concurrency}
                  onChange={(e) => setConcurrency(e.target.value)}
                />
              </label>
              <label className="text-[11px] text-subtle">
                Timeout (s)
                <input
                  className={inputClass}
                  type="number"
                  min={1}
                  placeholder={String(settings?.default_timeout_seconds ?? 120)}
                  value={timeoutSeconds}
                  onChange={(e) => setTimeoutSeconds(e.target.value)}
                />
              </label>
              <label className="text-[11px] text-subtle">
                Retries
                <input
                  className={inputClass}
                  type="number"
                  min={0}
                  max={5}
                  value={retries}
                  onChange={(e) => setRetries(Number(e.target.value))}
                />
              </label>
            </div>
          </div>
        ) : null}

        {error ? <p className={clsx("mt-2 text-xs text-danger")}>{error}</p> : null}
      </div>
    </div>
  );
}
