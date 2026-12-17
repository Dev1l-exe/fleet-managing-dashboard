import { useEffect, useState } from "react";
import clsx from "clsx";

import { ConsoleModal } from "./components/ConsoleModal";
import { ScreenViewer } from "./components/ScreenViewer";
import { Toasts } from "./components/Toasts";
import { Button } from "./components/ui";
import { Blocks } from "./pages/Blocks";
import { Dashboard } from "./pages/Dashboard";
import { History } from "./pages/History";
import { Inventory } from "./pages/Inventory";
import { Login } from "./pages/Login";
import { Settings } from "./pages/Settings";
import { useFleetStore } from "./store/useFleetStore";
import { applyTheme, normalizePalette, type ThemeMode } from "./utils/theme";

type View = "dashboard" | "inventory" | "blocks" | "history" | "settings";

const NAV: { id: View; label: string }[] = [
  { id: "dashboard", label: "Dashboard" },
  { id: "inventory", label: "Inventory" },
  { id: "blocks", label: "Blocks" },
  { id: "history", label: "History" },
  { id: "settings", label: "Settings" },
];

export default function App() {
  const user = useFleetStore((state) => state.user);
  const authChecked = useFleetStore((state) => state.authChecked);
  const checkAuth = useFleetStore((state) => state.checkAuth);
  const logout = useFleetStore((state) => state.logout);
  const socketOpen = useFleetStore((state) => state.socketOpen);
  const hosts = useFleetStore((state) => state.hosts);
  const screenHostId = useFleetStore((state) => state.screenHostId);
  const closeScreen = useFleetStore((state) => state.closeScreen);
  const settings = useFleetStore((state) => state.settings);
  const saveSettings = useFleetStore((state) => state.saveSettings);
  const setError = useFleetStore((state) => state.setError);
  const [view, setView] = useState<View>("dashboard");
  const [resolvedMode, setResolvedMode] = useState<"dark" | "light">(
    document.documentElement.dataset.mode === "light" ? "light" : "dark",
  );

  useEffect(() => {
    void checkAuth();
  }, [checkAuth]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{ mode?: string }>).detail;
      setResolvedMode(detail?.mode === "light" ? "light" : "dark");
    };
    window.addEventListener("fleet-theme-change", handler);
    return () => window.removeEventListener("fleet-theme-change", handler);
  }, []);

  useEffect(() => {
    if (!settings) return;
    applyTheme(settings.theme_mode, normalizePalette(settings.theme_palette), settings.theme_accent);
  }, [settings]);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const handler = () => {
      const current = useFleetStore.getState().settings;
      if (current?.theme_mode === "system") {
        applyTheme("system", normalizePalette(current.theme_palette), current.theme_accent);
      }
    };
    media.addEventListener("change", handler);
    return () => media.removeEventListener("change", handler);
  }, []);

  const toggleTheme = async () => {
    const current = useFleetStore.getState().settings;
    const next: ThemeMode = resolvedMode === "light" ? "dark" : "light";
    applyTheme(next, normalizePalette(current?.theme_palette ?? "default"), current?.theme_accent ?? "");
    if (!current) return;
    try {
      await saveSettings({ ...current, theme_mode: next });
    } catch (error) {
      setError(error instanceof Error ? error.message : String(error));
    }
  };

  useEffect(() => {
    if (user && new URLSearchParams(window.location.search).get("connect") === "this-pc") {
      setView("inventory");
    }
  }, [user]);

  if (!authChecked) {
    return (
      <div className="flex min-h-full items-center justify-center text-sm text-subtle">Loading fleet dashboard...</div>
    );
  }

  if (!user) {
    return <Login />;
  }

  return (
    <div className="flex min-h-full flex-col">
      <header className="sticky top-0 z-20 border-b border-line bg-app/90 backdrop-blur">
        <div className="mx-auto flex w-full max-w-7xl flex-wrap items-center gap-3 px-4 py-3 md:px-6">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-accent/15 text-accent-text">
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={1.7}>
                <rect x="3" y="4" width="18" height="12" rx="2" />
                <path d="M8 20h8M12 16v4" strokeLinecap="round" />
              </svg>
            </span>
            <span className="text-sm font-semibold text-fg">Fleet Dashboard</span>
          </div>

          <nav className="flex flex-wrap items-center gap-1">
            {NAV.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setView(item.id)}
                className={clsx(
                  "rounded-md px-3 py-1.5 text-xs font-medium transition",
                  view === item.id ? "bg-raised text-fg" : "text-subtle hover:text-fg",
                )}
              >
                {item.label}
              </button>
            ))}
          </nav>

          <div className="ml-auto flex items-center gap-3">
            <button
              type="button"
              onClick={() => void toggleTheme()}
              aria-label={resolvedMode === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              title={resolvedMode === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              className="rounded-md border border-line-strong p-1.5 text-subtle transition hover:border-subtle hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/50"
            >
              {resolvedMode === "dark" ? (
                <svg viewBox="0 0 20 20" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={1.6}>
                  <circle cx="10" cy="10" r="3.5" />
                  <path d="M10 2.5v1.8M10 15.7v1.8M2.5 10h1.8M15.7 10h1.8M4.7 4.7l1.3 1.3M14 14l1.3 1.3M15.3 4.7L14 6M6 14l-1.3 1.3" strokeLinecap="round" />
                </svg>
              ) : (
                <svg viewBox="0 0 20 20" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={1.6}>
                  <path d="M16.5 12.2A7 7 0 017.8 3.5a7 7 0 108.7 8.7z" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              )}
            </button>
            <span
              className={clsx("inline-flex items-center gap-1.5 text-[11px]", socketOpen ? "text-success" : "text-warning")}
              title={socketOpen ? "Live updates connected" : "Reconnecting..."}
            >
              <span className={clsx("h-1.5 w-1.5 rounded-full", socketOpen ? "bg-success" : "bg-warning animate-pulse")} />
              {socketOpen ? "live" : "connecting"}
            </span>
            <span className="text-xs text-faint">{user}</span>
            <Button size="sm" onClick={() => void logout()}>
              Sign out
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-5 md:px-6">
        {view === "dashboard" ? <Dashboard /> : null}
        {view === "inventory" ? <Inventory /> : null}
        {view === "blocks" ? <Blocks /> : null}
        {view === "history" ? <History /> : null}
        {view === "settings" ? <Settings /> : null}
      </main>

      <ConsoleModal />
      <Toasts onOpenBlocks={() => setView("blocks")} />
      {screenHostId ? (
        (() => {
          const screenHost = hosts.find((host) => host.id === screenHostId);
          return screenHost ? <ScreenViewer host={screenHost} onClose={closeScreen} /> : null;
        })()
      ) : null}
    </div>
  );
}
