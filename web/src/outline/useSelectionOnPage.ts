/** Keeps the selection on the page: off the cells that a folded section hides. */

import { useEffect, useState } from "react";
import type { UiState } from "../notebook/ui";
import type { ClientView, NotebookClient } from "../sync/client";
import { selectionKeeper } from "./sections";

export function useSelectionOnPage(client: NotebookClient, view: ClientView, ui: UiState, select: (id: string) => void): void {
  const [keep] = useState(selectionKeeper);
  const cells = view.state?.cells;
  const { selected } = ui;
  const typing = selected !== null && (ui.mode === "edit" || view.drafts[selected] !== undefined);
  useEffect(() => {
    if (cells === undefined || selected === null) return;
    const rescue = keep(cells, selected, typing);
    if (rescue === null) return;
    if ("select" in rescue) select(rescue.select);
    else for (const id of rescue.unfold) client.setFlag(id, "folded", null);
  }, [client, keep, cells, selected, typing, select]);
}
