/** The colour theme. Two are Quire's own; the others follow well-known code editor themes (styles/themes.css).
 * index.html puts the stored theme on the page before first paint. */

import { useSyncExternalStore } from "react";

/** Whether a theme is dark or light: what frames, plots and diagrams need to know about it. */
export type Scheme = "dark" | "light";

export interface Theme {
  /** The value of `data-theme` on the page, and the stored choice. */
  id: string;
  name: string;
  scheme: Scheme;
  /** Where the palette comes from, shown next to the name. */
  origin: "Quire" | "Sublime Text" | "VS Code" | "Editors";
}

export const THEMES: readonly Theme[] = [
  { id: "dark", name: "Ink", scheme: "dark", origin: "Quire" },
  { id: "light", name: "Paper", scheme: "light", origin: "Quire" },
  { id: "monokai", name: "Monokai", scheme: "dark", origin: "Sublime Text" },
  { id: "mariana", name: "Mariana", scheme: "dark", origin: "Sublime Text" },
  { id: "dark-plus", name: "Dark+", scheme: "dark", origin: "VS Code" },
  { id: "light-plus", name: "Light+", scheme: "light", origin: "VS Code" },
  { id: "one-dark", name: "One Dark", scheme: "dark", origin: "Editors" },
  { id: "dracula", name: "Dracula", scheme: "dark", origin: "Editors" },
  { id: "nord", name: "Nord", scheme: "dark", origin: "Editors" },
  { id: "solarized-dark", name: "Solarized Dark", scheme: "dark", origin: "Editors" },
  { id: "solarized-light", name: "Solarized Light", scheme: "light", origin: "Editors" },
  { id: "github-light", name: "GitHub Light", scheme: "light", origin: "Editors" },
];

const INK = THEMES[0]!;
const STORAGE_KEY = "quire.theme";
const listeners = new Set<() => void>();

/** The theme on the page. An id this version does not know (a stored one from another version) has no
 * colours in the style sheet, so the page shows Ink: that is what this returns too. */
export function currentTheme(): Theme {
  const id = document.documentElement.dataset.theme;
  return THEMES.find((theme) => theme.id === id) ?? INK;
}

export function setTheme(id: string): void {
  if (!THEMES.some((theme) => theme.id === id)) throw new Error(`no theme with id '${id}'`);
  document.documentElement.dataset.theme = id;
  try {
    localStorage.setItem(STORAGE_KEY, id);
  } catch {
    // Storage can be blocked (private window): the theme still applies for this visit.
  }
  for (const listener of listeners) listener();
}

export function nextTheme(): void {
  const index = THEMES.indexOf(currentTheme());
  setTheme(THEMES[(index + 1) % THEMES.length]!.id);
}

/** Calls `listener` after each change of the theme. Returns what stops that. */
export function onThemeChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useTheme(): Theme {
  return useSyncExternalStore(onThemeChange, currentTheme, () => INK);
}
