/** The open notebooks of the window, as tabs. Pure: a state goes in, a new state comes out. */

export interface Tabs {
  /** Notebook paths, relative to the served folder, in the order of the tabs. */
  open: readonly string[];
  /** The notebook on show; null when no tab is open. */
  active: string | null;
}

export const NO_TABS: Tabs = { open: [], active: null };

/** Opens a notebook in a new tab at the end, or goes to its tab when it has one. */
export function openTab(tabs: Tabs, path: string): Tabs {
  if (tabs.open.includes(path)) return tabs.active === path ? tabs : { ...tabs, active: path };
  return { open: [...tabs.open, path], active: path };
}

/** Closes a tab. When it was on show, the tab on its right shows, else the one on its left. */
export function closeTab(tabs: Tabs, path: string): Tabs {
  const index = tabs.open.indexOf(path);
  if (index === -1) return tabs;
  const open = tabs.open.filter((other) => other !== path);
  const active = tabs.active !== path ? tabs.active : (open[index] ?? open[index - 1] ?? null);
  return { open, active };
}

/** The notebook of a page address: `/?path=<relative path>`. */
export function pathOfUrl(search: string): string | null {
  const path = new URLSearchParams(search).get("path");
  return path === null || path === "" ? null : path;
}

/** The page address that shows a notebook; `/` when none is open. */
export function urlOf(path: string | null): string {
  return path === null ? "/" : `/?path=${encodeURIComponent(path)}`;
}

/** Where the browser keeps the tabs. Each served folder has its own: two servers may be open in one browser. */
export function storageKey(root: string): string {
  return `quire.tabs:${root}`;
}

/** The tabs kept in the browser. What cannot be read as tabs is no tabs: the window starts empty. */
export function parseStored(text: string | null): Tabs {
  if (text === null) return NO_TABS;
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return NO_TABS;
  }
  if (typeof data !== "object" || data === null) return NO_TABS;
  const { open, active } = data as { open?: unknown; active?: unknown };
  if (!Array.isArray(open)) return NO_TABS;
  const paths = [...new Set(open.filter((path): path is string => typeof path === "string" && path !== ""))];
  return { open: paths, active: typeof active === "string" && paths.includes(active) ? active : (paths[0] ?? null) };
}

/** The tabs after a reload: those kept in the browser, and the notebook the address names, on show. */
export function restoreTabs(stored: Tabs, fromUrl: string | null): Tabs {
  return fromUrl === null ? stored : openTab(stored, fromUrl);
}

/** Leaves out the tabs of notebooks that are no longer there. */
export function keepExisting(tabs: Tabs, exists: (path: string) => boolean): { tabs: Tabs; missing: string[] } {
  const missing = tabs.open.filter((path) => !exists(path));
  return { tabs: missing.reduce(closeTab, tabs), missing };
}

export interface TabLabel {
  /** The file name. */
  name: string;
  /** For two notebooks of one name: the end of the folder path that tells them apart ("./" for the root). */
  folder: string | null;
}

function foldersOf(path: string): string[] {
  return path.split("/").slice(0, -1);
}

/**
 * The label of each tab: its file name, and for notebooks that share one, as few of the last folders
 * of the path as tell them apart.
 */
export function tabLabels(paths: readonly string[]): Map<string, TabLabel> {
  const byName = new Map<string, string[]>();
  for (const path of paths) {
    const name = path.slice(path.lastIndexOf("/") + 1);
    byName.set(name, [...(byName.get(name) ?? []), path]);
  }
  const labels = new Map<string, TabLabel>();
  for (const [name, group] of byName) {
    if (group.length === 1) {
      labels.set(group[0]!, { name, folder: null });
      continue;
    }
    const deepest = Math.max(...group.map((path) => foldersOf(path).length));
    let depth = 1;
    const hint = (path: string) => {
      const folders = foldersOf(path);
      return folders.length === 0 ? "./" : folders.slice(-depth).join("/");
    };
    while (depth < deepest && new Set(group.map(hint)).size < group.length) depth += 1;
    for (const path of group) labels.set(path, { name, folder: hint(path) });
  }
  return labels;
}
