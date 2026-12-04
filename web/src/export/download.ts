/** Makes an export file in the page and hands it to the browser: a download, or a print to PDF. */

import mermaidUrl from "mermaid/dist/mermaid.min.js?url";
import plotlyUrl from "plotly.js-dist-min/plotly.min.js?url";
import { loadLibrary } from "../lib/SandboxFrame";
import { type ExportDoc, fileName } from "./document";
import { type Library, toHtml } from "./html";
import { toPercentScript } from "./python";

const LIBRARY_URLS: Record<Library, string> = { plotly: plotlyUrl, mermaid: mermaidUrl };
/** The print tab reads the file at once; the link to it may go well after that. */
const PRINT_URL_LIFE_MS = 60_000;

function save(text: string, type: string, name: string): void {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

function html(doc: ExportDoc): Promise<string> {
  return toHtml(doc, (library) => loadLibrary(LIBRARY_URLS[library]));
}

/** Saves the notebook as a file in the browser's downloads. */
export async function download(kind: "py" | "html", doc: ExportDoc): Promise<void> {
  if (kind === "py") save(toPercentScript(doc), "text/x-python", fileName(doc.name, "py"));
  else save(await html(doc), "text/html", fileName(doc.name, "html"));
}

/**
 * A PDF is the HTML file printed by the browser: it opens in `tab` and the print dialog follows, with the
 * notebook's name as the file name. The click opened the tab; it gets the file when the file is ready.
 */
export async function printToPdf(doc: ExportDoc, tab: Window): Promise<void> {
  const url = URL.createObjectURL(new Blob([await html(doc)], { type: "text/html" }));
  tab.location.href = `${url}#print`;
  setTimeout(() => URL.revokeObjectURL(url), PRINT_URL_LIFE_MS);
}
