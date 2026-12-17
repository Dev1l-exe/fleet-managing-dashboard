import { useEffect, useRef } from "react";
import { FitAddon } from "@xterm/addon-fit";
import { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";

import { useFleetStore } from "../store/useFleetStore";

export function NodeTerminal({ hostId }: { hostId: string }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const writtenRef = useRef(0);
  const text = useFleetStore((state) => state.outputs[hostId]?.text ?? "");

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const term = new Terminal({
      convertEol: true,
      fontSize: 12,
      fontFamily: "Cascadia Mono, Consolas, monospace",
      scrollback: 5000,
      theme: { background: "#0b1220", foreground: "#e2e8f0", cursor: "#38bdf8" },
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(container);
    termRef.current = term;
    writtenRef.current = 0;

    const doFit = () => {
      try {
        fit.fit();
      } catch {
        /* container may be hidden */
      }
    };
    const raf = requestAnimationFrame(doFit);
    const observer = new ResizeObserver(doFit);
    observer.observe(container);

    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
      term.dispose();
      termRef.current = null;
    };
  }, [hostId]);

  useEffect(() => {
    const term = termRef.current;
    if (!term) return;
    if (text.length < writtenRef.current) writtenRef.current = 0;
    if (text.length > writtenRef.current) {
      term.write(text.slice(writtenRef.current));
      writtenRef.current = text.length;
    }
  }, [text]);

  return <div ref={containerRef} className="h-full w-full overflow-hidden rounded-md bg-[#0b1220] p-1" />;
}
