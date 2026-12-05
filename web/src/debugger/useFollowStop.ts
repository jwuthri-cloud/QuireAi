/** At each stop, the cell where the code paused becomes the selected cell: its editor opens, with the
 * paused line marked and scrolled into view (gutter.ts). Every page of the notebook follows the stop. */

import { useEffect, useSyncExternalStore } from "react";
import type { NotebookClient } from "../sync/client";
import { placeOf } from "./link";

export function useFollowStop(client: NotebookClient, select: (cellId: string) => void): void {
  const view = useSyncExternalStore(client.debug.subscribe, client.debug.getView, client.debug.getView);
  const place = placeOf(view);
  const cell = place?.cell ?? null;
  const key = cell === null ? null : place?.key;
  useEffect(() => {
    if (cell !== null && key !== undefined) select(cell);
  }, [cell, key, select]);
}
