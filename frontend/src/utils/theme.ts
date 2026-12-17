export type ThemeMode = "dark" | "light" | "system";

export type ThemePalette = "default" | "emerald" | "violet" | "amber" | "rose" | "custom";

export interface ThemeChoice {
  mode: ThemeMode;
  palette: ThemePalette;
  accent: string;
}

export const THEME_STORAGE_KEY = "fleet-theme";

export const PALETTES: { id: ThemePalette; label: string; swatch: string }[] = [
  { id: "default", label: "Default", swatch: "#0284c7" },
  { id: "emerald", label: "Emerald", swatch: "#059669" },
  { id: "violet", label: "Violet", swatch: "#7c3aed" },
  { id: "amber", label: "Amber", swatch: "#d97706" },
  { id: "rose", label: "Rose", swatch: "#e11d48" },
  { id: "custom", label: "Custom", swatch: "#0ea5e9" },
];

const BUILT_IN = new Set<string>(["default", "emerald", "violet", "amber", "rose"]);

export function normalizeMode(value: unknown): ThemeMode {
  return value === "light" || value === "system" || value === "dark" ? value : "dark";
}

export function normalizePalette(value: unknown): ThemePalette {
  return typeof value === "string" && (BUILT_IN.has(value) || value === "custom")
    ? (value as ThemePalette)
    : "default";
}

export function normalizeHex(value: unknown): string {
  if (typeof value !== "string") return "";
  const match = /^#?([0-9a-f]{6})$/i.exec(value.trim());
  return match ? `#${match[1].toLowerCase()}` : "";
}

export function resolveMode(mode: ThemeMode): "dark" | "light" {
  if (mode !== "system") return mode;
  if (typeof window === "undefined" || !window.matchMedia) return "dark";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function hexToRgb(hex: string): [number, number, number] | null {
  const normalized = normalizeHex(hex);
  if (!normalized) return null;
  return [
    parseInt(normalized.slice(1, 3), 16),
    parseInt(normalized.slice(3, 5), 16),
    parseInt(normalized.slice(5, 7), 16),
  ];
}

function luminance([r, g, b]: [number, number, number]): number {
  const channel = (value: number) => {
    const scaled = value / 255;
    return scaled <= 0.03928 ? scaled / 12.92 : ((scaled + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function accentTextColor(rgb: [number, number, number], mode: "dark" | "light"): string {
  const [r, g, b] = rgb;
  const lum = luminance(rgb);
  if (mode === "dark") {
    if (lum >= 0.35) return `${r} ${g} ${b}`;
    const lift = (value: number) => Math.round(value + (255 - value) * 0.45);
    return `${lift(r)} ${lift(g)} ${lift(b)}`;
  }
  if (lum <= 0.35) return `${r} ${g} ${b}`;
  const lower = (value: number) => Math.round(value * 0.62);
  return `${lower(r)} ${lower(g)} ${lower(b)}`;
}

export function applyTheme(mode: ThemeMode, palette: ThemePalette, accent: string): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  const resolved = resolveMode(mode);
  const safePalette = normalizePalette(palette);
  const hex = normalizeHex(accent);

  root.dataset.mode = resolved;
  root.dataset.palette = safePalette;
  root.style.colorScheme = resolved;
  root.classList.toggle("dark", resolved === "dark");

  if (safePalette === "custom" && hex) {
    const rgb = hexToRgb(hex);
    if (rgb) {
      root.style.setProperty("--c-accent", `${rgb[0]} ${rgb[1]} ${rgb[2]}`);
      root.style.setProperty("--c-accent-text", accentTextColor(rgb, resolved));
      root.style.setProperty(
        "--c-accent-fg",
        luminance(rgb) > 0.55 ? "15 23 42" : "255 255 255",
      );
    }
  } else {
    root.style.removeProperty("--c-accent");
    root.style.removeProperty("--c-accent-text");
    root.style.removeProperty("--c-accent-fg");
  }

  try {
    localStorage.setItem(
      THEME_STORAGE_KEY,
      JSON.stringify({ mode, palette: safePalette, accent: hex }),
    );
  } catch {
    /* storage may be unavailable */
  }

  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("fleet-theme-change", { detail: { mode: resolved } }));
  }
}

export function loadStoredTheme(): ThemeChoice | null {
  try {
    const raw = localStorage.getItem(THEME_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ThemeChoice>;
    return {
      mode: normalizeMode(parsed.mode),
      palette: normalizePalette(parsed.palette),
      accent: normalizeHex(parsed.accent),
    };
  } catch {
    return null;
  }
}

if (typeof document !== "undefined") {
  const stored = loadStoredTheme();
  if (stored) applyTheme(stored.mode, stored.palette, stored.accent);
}
