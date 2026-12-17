import { create } from "zustand";

import { api, ApiError } from "../api/client";
import { openSocket } from "../api/ws";
import type {
  BlockCompletion,
  ExecRequest,
  Host,
  HostInput,
  InventoryExport,
  NodeOutput,
  QuickCommand,
  Run,
  RunNode,
  Settings,
  TestHostInput,
  TestResult,
  WsEvent,
} from "../types";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}

interface FleetState {
  user: string | null;
  authChecked: boolean;
  hosts: Host[];
  settings: Settings | null;
  statuses: Record<string, string>;
  selected: string[];
  currentRun: Run | null;
  outputs: Record<string, NodeOutput>;
  consoleOpen: boolean;
  screenHostId: string | null;
  socket: WebSocket | null;
  socketOpen: boolean;
  loading: boolean;
  error: string | null;
  notifications: BlockCompletion[];

  setError: (message: string | null) => void;
  checkAuth: () => Promise<void>;
  login: (username: string, password: string) => Promise<boolean>;
  logout: () => Promise<void>;

  loadHosts: () => Promise<void>;
  loadSettings: () => Promise<void>;

  toggleSelect: (id: string) => void;
  selectAll: () => void;
  selectActive: () => void;
  selectHosts: (ids: string[]) => void;
  deselectAll: () => void;

  createHost: (input: HostInput) => Promise<Host>;
  updateHost: (id: string, input: Partial<HostInput>) => Promise<Host>;
  deleteHost: (id: string) => Promise<void>;
  testHost: (id: string) => Promise<TestResult>;
  testAdhoc: (input: TestHostInput) => Promise<TestResult>;

  runCommand: (request: ExecRequest) => Promise<Run | null>;
  cancelRun: () => Promise<void>;
  setCurrentRun: (run: Run | null) => void;

  saveSettings: (settings: Settings) => Promise<void>;
  saveQuickCommands: (commands: QuickCommand[]) => Promise<void>;
  exportInventory: (includeSecrets: boolean) => Promise<InventoryExport>;
  importInventory: (payload: InventoryExport, merge: boolean) => Promise<number>;

  ensureSocket: () => void;
  applyEvent: (event: WsEvent) => void;

  dismissNotification: (id: string) => void;
  clearNotifications: () => void;

  openConsole: () => void;
  closeConsole: () => void;

  openScreen: (hostId: string) => void;
  closeScreen: () => void;
}

function statusOf(host: Host, statuses: Record<string, string>): string {
  return statuses[host.id] ?? host.last_status ?? "unknown";
}

export const useFleetStore = create<FleetState>((set, get) => ({
  user: null,
  authChecked: false,
  hosts: [],
  settings: null,
  statuses: {},
  selected: [],
  currentRun: null,
  outputs: {},
  consoleOpen: false,
  screenHostId: null,
  socket: null,
  socketOpen: false,
  loading: false,
  error: null,
  notifications: [],

  setError: (message) => set({ error: message }),

  checkAuth: async () => {
    try {
      const me = await api.me();
      set({ user: me.user, authChecked: true });
      get().ensureSocket();
      await Promise.all([get().loadHosts(), get().loadSettings()]);
    } catch {
      set({ user: null, authChecked: true });
    }
  },

  login: async (username, password) => {
    set({ loading: true, error: null });
    try {
      const me = await api.login(username, password);
      set({ user: me.user, loading: false });
      get().ensureSocket();
      await Promise.all([get().loadHosts(), get().loadSettings()]);
      return true;
    } catch (error) {
      set({ loading: false, error: errorMessage(error) });
      return false;
    }
  },

  logout: async () => {
    try {
      await api.logout();
    } catch {
      /* ignore */
    }
    get().socket?.close();
    set({
      user: null,
      socket: null,
      socketOpen: false,
      hosts: [],
      statuses: {},
      settings: null,
      selected: [],
      currentRun: null,
      outputs: {},
      consoleOpen: false,
      screenHostId: null,
      notifications: [],
    });
  },

  loadHosts: async () => {
    try {
      const hosts = await api.listHosts();
      const current = get().statuses;
      const statuses: Record<string, string> = {};
      for (const host of hosts) {
        statuses[host.id] = current[host.id] ?? host.last_status ?? "unknown";
      }
      set({ hosts, statuses });
    } catch (error) {
      set({ error: errorMessage(error) });
    }
  },

  loadSettings: async () => {
    try {
      set({ settings: await api.getSettings() });
    } catch (error) {
      set({ error: errorMessage(error) });
    }
  },

  toggleSelect: (id) => {
    const selected = get().selected;
    set({ selected: selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id] });
  },

  selectAll: () => set({ selected: get().hosts.map((host) => host.id) }),

  selectActive: () => {
    const { hosts, statuses } = get();
    set({ selected: hosts.filter((host) => statusOf(host, statuses) === "online").map((h) => h.id) });
  },

  selectHosts: (ids) => {
    set({ selected: Array.from(new Set(ids)) });
  },

  deselectAll: () => set({ selected: [] }),

  createHost: async (input) => {
    const host = await api.createHost(input);
    await get().loadHosts();
    return host;
  },

  updateHost: async (id, input) => {
    const host = await api.updateHost(id, input);
    await get().loadHosts();
    return host;
  },

  deleteHost: async (id) => {
    await api.deleteHost(id);
    set({ selected: get().selected.filter((x) => x !== id) });
    await get().loadHosts();
  },

  testHost: (id) => api.testHost(id),
  testAdhoc: (input) => api.testAdhoc(input),

  runCommand: async (request) => {
    set({ loading: true, error: null });
    try {
      const run = await api.startExec(request);
      const outputs: Record<string, NodeOutput> = {};
      for (const id of run.host_ids) {
        outputs[id] = { text: "" };
      }
      set({
        currentRun: run,
        outputs,
        loading: false,
        consoleOpen: true,
      });
      get().ensureSocket();
      return run;
    } catch (error) {
      set({ loading: false, error: errorMessage(error) });
      return null;
    }
  },

  cancelRun: async () => {
    const run = get().currentRun;
    if (!run) return;
    try {
      const updated = await api.cancelRun(run.id);
      set({ currentRun: updated });
    } catch (error) {
      set({ error: errorMessage(error) });
    }
  },

  setCurrentRun: (run) => set({ currentRun: run }),

  saveSettings: async (settings) => {
    const saved = await api.updateSettings(settings);
    set({ settings: saved });
  },

  saveQuickCommands: async (commands) => {
    const current = get().settings;
    if (!current) throw new Error("Settings are still loading.");
    await get().saveSettings({ ...current, quick_commands: commands });
  },

  exportInventory: (includeSecrets) => api.exportInventory(includeSecrets),

  importInventory: async (payload, merge) => {
    const result = await api.importInventory(payload, merge);
    await Promise.all([get().loadHosts(), get().loadSettings()]);
    return result.count;
  },

  ensureSocket: () => {
    const existing = get().socket;
    if (existing && (existing.readyState === WebSocket.OPEN || existing.readyState === WebSocket.CONNECTING)) {
      return;
    }
    const socket = openSocket(
      (event) => get().applyEvent(event),
      () => {
        if (get().socket === socket) set({ socketOpen: true });
      },
      () => {
        // Ignore close events from a socket that has already been replaced.
        if (get().socket !== socket) return;
        set({ socketOpen: false, socket: null });
        if (get().user) {
          window.setTimeout(() => get().ensureSocket(), 3000);
        }
      },
    );
    set({ socket });
  },

  applyEvent: (event) => {
    const state = get();
    if (event.type === "block:complete" && event.run_id && event.block && event.summary) {
      if (state.notifications.some((item) => item.id === event.run_id)) return;
      const completion: BlockCompletion = {
        id: event.run_id,
        run_id: event.run_id,
        reason: event.reason === "auto" ? "auto" : "manual",
        block: event.block,
        summary: event.summary,
        created_at: Date.now(),
      };
      set({ notifications: [completion, ...state.notifications].slice(0, 4) });
      return;
    }
    if (event.type === "host:status" && event.host_id && event.status) {
      set({ statuses: { ...state.statuses, [event.host_id]: event.status } });
      return;
    }
    const run = state.currentRun;
    if (!run || event.run_id !== run.id) return;

    if ((event.type === "node:stdout" || event.type === "node:stderr") && event.host_id) {
      const previous = state.outputs[event.host_id] ?? { text: "" };
      const chunk = event.data ?? "";
      const decorated = event.type === "node:stderr" ? `\u001b[31m${chunk}\u001b[0m` : chunk;
      set({
        outputs: {
          ...state.outputs,
          [event.host_id]: { text: previous.text + decorated },
        },
      });
      return;
    }

    if ((event.type === "node:status" || event.type === "node:exit") && event.host_id) {
      const updated: RunNode | undefined = event.node;
      if (!updated) return;
      const nodes = run.nodes.map((node) => (node.host_id === updated.host_id ? { ...node, ...updated } : node));
      set({ currentRun: { ...run, nodes } });
      return;
    }

    if (event.type === "run:complete" && event.run) {
      // Fold connectivity-relevant run outcomes into the host status map. Other
      // node results (auth failures, timeouts) say nothing about reachability, and
      // the health monitor will refresh them on its next pass.
      const statuses = { ...state.statuses };
      for (const node of event.run.nodes) {
        if (node.status === "success") statuses[node.host_id] = "online";
        else if (node.status === "unreachable") statuses[node.host_id] = "offline";
      }
      set({ currentRun: event.run, statuses });
    }
  },

  openConsole: () => set({ consoleOpen: true }),
  closeConsole: () => set({ consoleOpen: false }),

  dismissNotification: (id) =>
    set((state) => ({ notifications: state.notifications.filter((item) => item.id !== id) })),
  clearNotifications: () => set({ notifications: [] }),

  openScreen: (hostId) => set({ screenHostId: hostId }),
  closeScreen: () => set({ screenHostId: null }),
}));
