/** Whether the drawer under the notebook is open, and on which tab: kept in the browser. */

import type { DrawerTab } from "../notebook/ui";

// "shown" or "hidden". The key is older than the tabs: the drawer then held the terminal only.
const OPEN_KEY = "quire.terminal";
const TAB_KEY = "quire.drawer";

/** The open tab that the two kept values stand for, or null for a closed drawer. */
export function parseDrawer(open: string | null, tab: string | null): DrawerTab | null {
  if (open !== "shown") return null;
  if (tab === "variables" || tab === "debugger") return tab;
  return "terminal"; // no tab was kept before the drawer had tabs
}

export function storedDrawer(): DrawerTab | null {
  try {
    return parseDrawer(localStorage.getItem(OPEN_KEY), localStorage.getItem(TAB_KEY));
  } catch {
    return null; // storage blocked: the drawer starts closed
  }
}

export function rememberDrawer(tab: DrawerTab | null): void {
  try {
    localStorage.setItem(OPEN_KEY, tab === null ? "hidden" : "shown");
    if (tab !== null) localStorage.setItem(TAB_KEY, tab);
  } catch {
    // Storage blocked: the choice lasts for this visit only.
  }
}
