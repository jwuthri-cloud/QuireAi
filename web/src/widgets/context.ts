/** React access to the widget link of the open notebook. */

import { createContext, useContext } from "react";
import type { WidgetLink } from "./link";

/** Set by the client's provider (sync/store.tsx), and again by the Output widget for the outputs it
 * draws: those are in a React root of their own. */
export const WidgetLinkContext = createContext<WidgetLink | null>(null);

export function useWidgetLink(): WidgetLink {
  const link = useContext(WidgetLinkContext);
  if (link === null) throw new Error("a widget output needs a WidgetLinkContext above it");
  return link;
}
