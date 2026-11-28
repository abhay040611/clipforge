"use client";
import { Monitor, Moon, Sun } from "lucide-react";
import { useSyncExternalStore } from "react";

// System / light / dark, remembered on this device. The inline script in layout.tsx applies it before first paint,
// so there is no flash of the wrong theme. "system" removes the attribute and lets prefers-color-scheme decide.
export type Theme = "system" | "light" | "dark";
const KEY = "cf-theme";
const EVENT = "cf-theme-change";
const ORDER: Theme[] = ["system", "light", "dark"];

export const THEME_SCRIPT =
  `try{var t=localStorage.getItem("${KEY}");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;

function read(): Theme {
  try {
    const t = localStorage.getItem(KEY);
    return t === "light" || t === "dark" ? t : "system";
  } catch {
    return "system";
  }
}

function subscribe(cb: () => void) {
  window.addEventListener(EVENT, cb);
  window.addEventListener("storage", cb);
  return () => { window.removeEventListener(EVENT, cb); window.removeEventListener("storage", cb); };
}

export function setTheme(t: Theme) {
  try {
    if (t === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, t);
  } catch { /* private mode: still applies for this page */ }
  if (t === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = t;
  window.dispatchEvent(new Event(EVENT));
}

const META = {
  system: { icon: Monitor, label: "System theme" },
  light: { icon: Sun, label: "Light theme" },
  dark: { icon: Moon, label: "Dark theme" },
} as const;

export function ThemeToggle({ className = "" }: { className?: string }) {
  const theme = useSyncExternalStore(subscribe, read, () => "system" as Theme);
  const next = ORDER[(ORDER.indexOf(theme) + 1) % ORDER.length];
  const { icon: Icon, label } = META[theme];
  return (
    <button type="button" onClick={() => setTheme(next)} title={`${label} (click for ${META[next].label.toLowerCase()})`}
      aria-label={`${label}. Switch to ${META[next].label.toLowerCase()}`} data-testid="theme-toggle" data-theme-value={theme}
      className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border text-muted transition-colors hover:border-border-strong hover:text-text ${className}`}>
      <Icon className="h-4 w-4" aria-hidden />
    </button>
  );
}
