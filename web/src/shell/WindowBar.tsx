/** The top bar of the window: the wordmark, the tabs of the open notebooks, then what the page puts after them. */

import type { ReactNode } from "react";
import { TabsBar } from "./TabsBar";

export function WindowBar({ children }: { children: ReactNode }) {
  return (
    <header className="topbar">
      <span className="wordmark">Quire</span>
      <TabsBar />
      {children}
    </header>
  );
}
