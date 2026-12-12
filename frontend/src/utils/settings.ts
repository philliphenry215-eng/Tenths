import type { FontScale, StartingTabId, ThemeId, UserSettings } from "../types/api";
import { saveStoredUnits } from "./units";

export const SETTINGS_STORAGE_KEY = "tenths-settings";
export const LEGACY_THEME_STORAGE_KEY = "tenths-theme";
export const LEGACY_UNITS_STORAGE_KEY = "tenths-units";

export const DEFAULT_SETTINGS: UserSettings = {
  units: "metric",
  theme: "S4SGoldBlue",
  font_scale: 1,
  high_contrast: false,
  default_tab: "reader",
  show_experimental_tabs: false,
};

export const FONT_SCALE_OPTIONS: ReadonlyArray<{
  value: FontScale;
  label: string;
  percent: string;
  description: string;
}> = [
  { value: 0.9, label: "Compact", percent: "90%", description: "Fit more data on smaller laptop screens" },
  { value: 1, label: "Normal", percent: "100%", description: "Balanced default size for desk monitors" },
  { value: 1.15, label: "Large", percent: "115%", description: "Comfortable reading from a sim rig" },
  { value: 1.3, label: "Extra Large", percent: "130%", description: "Strong legibility for tired eyes or distance" },
  { value: 1.45, label: "Huge", percent: "145%", description: "Maximum text & chart label readability" },
];

export const THEME_OPTIONS: ReadonlyArray<{
  id: ThemeId;
  label: string;
  shortLabel: string;
  description: string;
  swatches: {
    canvas: string;
    panel: string;
    accent: string;
    secondary: string;
  };
}> = [
  {
    id: "S4SGoldBlue",
    label: "S4S Gold & Blue (Dark)",
    shortLabel: "Dark",
    description: "Signature dark pit-wall palette with gold highlights.",
    swatches: { canvas: "#0B0D12", panel: "#13161D", accent: "#FFD440", secondary: "#2D73DC" },
  },
  {
    id: "StealthDark",
    label: "Stealth Dark",
    shortLabel: "Stealth",
    description: "Clean monochrome dark theme with crisp white accents.",
    swatches: { canvas: "#0A0B0E", panel: "#121419", accent: "#FFFFFF", secondary: "#6E788A" },
  },
  {
    id: "S4SGoldBlueLight",
    label: "S4S Daylight (Light)",
    shortLabel: "Light",
    description: "High-visibility daylight canvas for bright rooms.",
    swatches: { canvas: "#EEF1F6", panel: "#FFFFFF", accent: "#D48E0C", secondary: "#195FD7" },
  },
];

export const STARTING_TAB_OPTIONS: ReadonlyArray<{
  id: StartingTabId;
  label: string;
  description: string;
}> = [
  { id: "reader", label: "Telemetry Workbench", description: "Open directly to Runs & Laps, multi-lap traces, Shock Histograms, and Car Setup." },
  { id: "doe", label: "Engineer", description: "Open directly to Lean Engineer (Next Move briefing, 4-Corner Setup Pad, and Test Plan)." },
];

const ALLOWED_FONT_SCALES: readonly FontScale[] = [0.9, 1, 1.15, 1.3, 1.45];

function isValidTheme(val: unknown): val is ThemeId {
  return val === "S4SGoldBlue" || val === "StealthDark" || val === "S4SGoldBlueLight";
}

function isValidTab(val: unknown): val is StartingTabId {
  return val === "reader" || val === "doe";
}

function normalizeFontScale(val: unknown): FontScale | null {
  if (typeof val !== "number" || !Number.isFinite(val)) return null;
  const rounded = Math.round(val * 100) / 100;
  for (const allowed of ALLOWED_FONT_SCALES) {
    if (Math.abs(rounded - allowed) < 0.001) return allowed;
  }
  return null;
}

export function sanitizeSettings(raw: unknown): UserSettings {
  if (!raw || typeof raw !== "object") {
    return { ...DEFAULT_SETTINGS };
  }
  const obj = raw as Record<string, unknown>;
  const units = obj.units === "standard" || obj.units === "metric" ? obj.units : DEFAULT_SETTINGS.units;
  const theme = isValidTheme(obj.theme) ? obj.theme : DEFAULT_SETTINGS.theme;
  const font_scale = normalizeFontScale(obj.font_scale) ?? DEFAULT_SETTINGS.font_scale;
  const high_contrast =
    typeof obj.high_contrast === "boolean" ? obj.high_contrast : DEFAULT_SETTINGS.high_contrast;
  const default_tab = isValidTab(obj.default_tab) ? obj.default_tab : DEFAULT_SETTINGS.default_tab;
  const show_experimental_tabs =
    typeof obj.show_experimental_tabs === "boolean"
      ? obj.show_experimental_tabs
      : DEFAULT_SETTINGS.show_experimental_tabs;

  return { units, theme, font_scale, high_contrast, default_tab, show_experimental_tabs };
}

export function readCachedSettings(): { settings: UserSettings; hadLocalCache: boolean } {
  try {
    const raw = localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (raw) {
      return { settings: sanitizeSettings(JSON.parse(raw)), hadLocalCache: true };
    }
    const legacyTheme = localStorage.getItem(LEGACY_THEME_STORAGE_KEY);
    const legacyUnits = localStorage.getItem(LEGACY_UNITS_STORAGE_KEY);
    if (legacyTheme || legacyUnits) {
      return {
        settings: sanitizeSettings({
          theme: legacyTheme,
          units: legacyUnits,
        }),
        hadLocalCache: true,
      };
    }
  } catch {
    // ignore storage access or parse errors
  }
  return { settings: { ...DEFAULT_SETTINGS }, hadLocalCache: false };
}

export function saveCachedSettings(settings: UserSettings): void {
  try {
    localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settings));
    localStorage.setItem(LEGACY_THEME_STORAGE_KEY, settings.theme);
    saveStoredUnits(settings.units);
  } catch {
    // ignore storage access errors
  }
}

export function applySettingsToDom(settings: UserSettings): void {
  const root = document.documentElement;
  root.dataset.theme = settings.theme;
  root.dataset.fontScale = String(settings.font_scale);
  root.dataset.contrast = settings.high_contrast ? "high" : "normal";
  root.style.setProperty("--font-scale", String(settings.font_scale));

  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.setAttribute("content", settings.theme === "S4SGoldBlueLight" ? "light" : "dark");
  }
}
