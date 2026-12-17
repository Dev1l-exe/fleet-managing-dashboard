import { useCallback, useEffect, useRef, useState } from "react";
import RFB from "@novnc/novnc";
import clsx from "clsx";

import { api } from "../api/client";
import type { Host, ScreenStats } from "../types";

type Phase = "connecting" | "connected" | "closed" | "error";

function formatBits(bitsPerSecond: number): string {
  if (bitsPerSecond >= 1_000_000) return `${(bitsPerSecond / 1_000_000).toFixed(1)} Mbps`;
  if (bitsPerSecond >= 1_000) return `${Math.round(bitsPerSecond / 1_000)} kbps`;
  return `${Math.round(bitsPerSecond)} bps`;
}

function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const minutes = Math.floor(total / 60);
  return minutes > 0 ? `${minutes}m ${total % 60}s` : `${total}s`;
}

function MonitorIcon() {
  return (
    <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.6}>
      <rect x="2.5" y="3.5" width="15" height="10" rx="1.5" />
      <path d="M7 16.5h6M10 13.5v3" strokeLinecap="round" />
    </svg>
  );
}

export function ScreenViewer({ host, onClose }: { host: Host; onClose: () => void }) {
  const frameRef = useRef<HTMLDivElement | null>(null);
  const surfaceRef = useRef<HTMLDivElement | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [phase, setPhase] = useState<Phase>("connecting");
  const [message, setMessage] = useState<string | null>(null);
  const [desktopName, setDesktopName] = useState("");
  const [resolution, setResolution] = useState("");
  const [fps, setFps] = useState(0);
  const [idleSeconds, setIdleSeconds] = useState(0);
  const [stats, setStats] = useState<ScreenStats | null>(null);
  const [fullscreen, setFullscreen] = useState(false);

  const close = useCallback(() => onClose(), [onClose]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !document.fullscreenElement) close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close]);

  useEffect(() => {
    const onFullscreenChange = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", onFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", onFullscreenChange);
  }, []);

  useEffect(() => {
    const surface = surfaceRef.current;
    if (!surface) return;

    surface.innerHTML = "";
    setPhase("connecting");
    setMessage(null);
    setFps(0);
    setIdleSeconds(0);
    setStats(null);
    setResolution("");
    setDesktopName("");
    setAttempt((value) => value);

    let disposed = false;
    let frames = 0;
    let lastFrameAt = Date.now();
    let rfb: RFB | null = null;

    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    const url = `${protocol}://${window.location.host}/ws/screen/${host.id}`;

    const readResolution = () => {
      const canvas = surface.querySelector("canvas");
      if (canvas && canvas.width > 0) setResolution(`${canvas.width} × ${canvas.height}`);
    };

    const start = async () => {
      try {
        const status = await api.getScreen(host.id);
        if (disposed) return;
        if (!status.enabled) {
          setPhase("error");
          setMessage("Screen view is not enabled for this host.");
          return;
        }
        if (!status.has_password) {
          setPhase("error");
          setMessage("No view-only password is stored for this host.");
          return;
        }
      } catch (error) {
        if (disposed) return;
        setPhase("error");
        setMessage(error instanceof Error ? error.message : "Could not check screen view availability.");
        return;
      }

      rfb = new RFB(surface, url, { shared: true });

      // noVNC 1.7's constructor resets every appearance/quality option, so
      // these must be assigned as properties afterwards or they silently do
      // nothing (viewOnly included).
      rfb.viewOnly = true;
      rfb.focusOnClick = false;
      rfb.clipViewport = false;
      rfb.scaleViewport = true;
      rfb.resizeSession = false;
      rfb.background = "#020617";
      // Pilot measurements (animated 1080p desktop, Tight):
      // q5/c2 ≈ 41 Mbps at 18 fps; noVNC's q6 default costs the same but is
      // slower, and higher quality roughly doubles the bitrate for no visible
      // gain at typical classroom text sizes.
      rfb.qualityLevel = 5;
      rfb.compressionLevel = 2;

      rfb.addEventListener("connect", () => {
        if (disposed) return;
        lastFrameAt = Date.now();
        setPhase("connected");
        window.setTimeout(readResolution, 100);
      });
      rfb.addEventListener("disconnect", (event: Event) => {
        if (disposed) return;
        const clean = Boolean((event as CustomEvent<{ clean?: boolean }>).detail?.clean);
        setPhase(clean ? "closed" : "error");
        setFps(0);
        if (!clean) setMessage("The screen connection ended unexpectedly.");
      });
      rfb.addEventListener("securityfailure", (event: Event) => {
        if (disposed) return;
        const reason = (event as CustomEvent<{ reason?: string }>).detail?.reason;
        setPhase("error");
        setMessage(reason ? `Target refused the connection: ${reason}` : "Target refused the connection.");
      });
      rfb.addEventListener("desktopname", (event: Event) => {
        if (disposed) return;
        const name = (event as CustomEvent<{ name?: string }>).detail?.name;
        if (name) setDesktopName(name);
      });
      // noVNC 1.7 publishes no per-frame DOM event, so count completed
      // framebuffer updates on the display object itself: Display.flip() runs
      // exactly once per finished update, including continuous updates.
      const display = (rfb as unknown as { _display?: { flip: (...args: unknown[]) => unknown } })._display;
      const originalFlip = display?.flip;
      if (display && typeof originalFlip === "function") {
        display.flip = function (this: unknown, ...args: unknown[]) {
          frames += 1;
          lastFrameAt = Date.now();
          return originalFlip.apply(this, args);
        };
      }
    };

    void start();

    const fpsTimer = window.setInterval(() => {
      setFps(frames);
      if (frames > 0) readResolution();
      frames = 0;
      setIdleSeconds(Math.max(0, Math.floor((Date.now() - lastFrameAt) / 1000)));
    }, 1000);

    return () => {
      disposed = true;
      window.clearInterval(fpsTimer);
      try {
        rfb?.disconnect();
      } catch {
        /* already gone */
      }
      surface.innerHTML = "";
    };
  }, [host.id, attempt]);

  useEffect(() => {
    let cancelled = false;
    const poll = async () => {
      try {
        const status = await api.getScreen(host.id);
        if (cancelled) return;
        setStats(status.active);
      } catch {
        /* transient; the next tick retries */
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 1000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [host.id, attempt]);

  const toggleFullscreen = () => {
    const element = frameRef.current;
    if (!element) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void element.requestFullscreen?.();
  };

  const reconnect = () => setAttempt((value) => value + 1);

  return (
    <div
      ref={frameRef}
      className="fixed inset-0 z-50 flex flex-col bg-app"
      role="dialog"
      aria-modal="true"
      aria-label={`Screen of ${host.display_name}`}
    >
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line bg-surface/95 px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-accent-text">
            <MonitorIcon />
          </span>
          <span className="truncate text-sm font-semibold text-fg">{host.display_name}</span>
          <span className="font-mono text-[11px] text-faint">{host.host}</span>
        </div>

        <span
          className={clsx(
            "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium",
            phase === "connected"
              ? "border-success/40 bg-success/10 text-success"
              : phase === "connecting"
                ? "border-warning/45 bg-warning/10 text-warning"
                : "border-line-strong bg-raised/60 text-muted",
          )}
        >
          <span
            className={clsx(
              "h-1.5 w-1.5 rounded-full",
              phase === "connected" ? "bg-success" : phase === "connecting" ? "bg-warning animate-pulse" : "bg-faint",
            )}
          />
          {phase === "connected" ? "live" : phase === "connecting" ? "connecting" : phase}
        </span>

        <span className="inline-flex items-center gap-1 rounded-full border border-line-strong bg-raised/60 px-2 py-0.5 text-[11px] font-medium text-muted">
          <svg viewBox="0 0 20 20" className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth={1.7}>
            <rect x="4" y="9" width="12" height="8" rx="1.5" />
            <path d="M7 9V6.5a3 3 0 016 0V9" strokeLinecap="round" />
          </svg>
          View only
        </span>

        <div className="ml-auto flex flex-wrap items-center gap-3 text-[11px] text-subtle">
          {resolution ? <span className="font-mono">{resolution}</span> : null}
          <span
            title={
              phase === "connected" && fps === 0
                ? idleSeconds >= 10
                  ? `Connected, but the remote screen has sent nothing for ${idleSeconds}s. The desktop may be locked or simply not changing.`
                  : "Connected. The remote screen has not changed, so there is nothing to send yet."
                : undefined
            }
          >
            {phase === "connected" && fps === 0 ? "idle" : `${fps} fps`}
          </span>
          <span>{stats ? formatBits(stats.down_bps) : "—"}</span>
          <span>{stats ? formatDuration(stats.duration_seconds) : "—"}</span>
          <button
            type="button"
            onClick={reconnect}
            className="rounded-md border border-line-strong px-2.5 py-1 text-xs font-medium text-muted hover:border-subtle"
          >
            Reconnect
          </button>
          <button
            type="button"
            onClick={toggleFullscreen}
            className="rounded-md border border-line-strong px-2.5 py-1 text-xs font-medium text-muted hover:border-subtle"
          >
            {fullscreen ? "Exit full screen" : "Full screen"}
          </button>
          <button
            type="button"
            onClick={close}
            className="rounded-md bg-raised px-2.5 py-1 text-xs font-medium text-fg hover:bg-line-strong"
          >
            Close
          </button>
        </div>
      </header>

      <div className="relative min-h-0 flex-1 p-3">
        <div ref={surfaceRef} className="h-full w-full overflow-hidden rounded-lg border border-line bg-surface" />

        {phase !== "connected" ? (
          <div className="absolute inset-0 flex items-center justify-center p-4">
            <div className="max-w-md rounded-xl border border-line bg-surface/95 px-5 py-4 text-center shadow-soft">
              <p className="text-sm font-medium text-fg">
                {phase === "connecting" ? "Connecting to the screen…" : phase === "closed" ? "Screen closed" : "Screen unavailable"}
              </p>
              {message ? <p className="mt-1 text-xs text-danger">{message}</p> : null}
              {phase !== "connecting" ? (
                <div className="mt-3 flex justify-center gap-2">
                  <button
                    type="button"
                    onClick={reconnect}
                    className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-accent-fg hover:bg-accent/90"
                  >
                    Try again
                  </button>
                  <button
                    type="button"
                    onClick={close}
                    className="rounded-md border border-line-strong px-3 py-1.5 text-xs font-medium text-muted hover:border-subtle"
                  >
                    Close
                  </button>
                </div>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>

      <footer className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line px-4 py-2 text-[11px] text-faint">
        <span>Read-only view. Keyboard and mouse input are disabled on the remote PC.</span>
        <span>Updates are sent only when the screen changes, so an idle desktop looks still.</span>
        {phase === "connected" && idleSeconds >= 10 ? (
          <span className="font-medium text-warning">
            No screen updates for {idleSeconds}s — the remote desktop may be locked or sitting idle.
          </span>
        ) : null}
        {desktopName ? <span className="truncate font-mono">{desktopName}</span> : null}
      </footer>
    </div>
  );
}
