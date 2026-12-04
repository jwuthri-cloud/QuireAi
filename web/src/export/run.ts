/** The export commands. The code that makes the files loads only when one is used. */

import type { NotebookClient } from "../sync/client";
import type { NotebookState } from "../sync/reducer";
import { exportDocOf } from "./document";

export type ExportKind = "py" | "html" | "pdf";

function failed(client: NotebookClient, error: unknown): void {
  client.notify("error", `The export failed: ${error instanceof Error ? error.message : String(error)}`);
}

export function runExport(kind: ExportKind, state: NotebookState, client: NotebookClient): void {
  // Taken now: what the page shows at the moment of the click, drafts included.
  const doc = exportDocOf(state, (cell) => client.sourceOf(cell));
  if (kind !== "pdf") {
    import("./download").then(({ download }) => download(kind, doc)).catch((error: unknown) => failed(client, error));
    return;
  }
  // The new tab must open within the click: a browser blocks one that a script opens later.
  const tab = window.open("", "_blank");
  if (tab === null) return failed(client, new Error("the browser did not open a new tab; allow pop-ups for Quire"));
  tab.opener = null;
  import("./download")
    .then(({ printToPdf }) => printToPdf(doc, tab))
    .catch((error: unknown) => {
      tab.close();
      failed(client, error);
    });
}
