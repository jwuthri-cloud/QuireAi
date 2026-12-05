/** The content of the kernel's tooltips in a code editor, drawn with React into CodeMirror's tooltip. */

import type { TooltipView } from "@codemirror/view";
import type { ReactNode } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { Ansi } from "../outputs/AnsiText";
import { highlightPython } from "./highlight";

function reactTooltip(className: string, content: ReactNode): TooltipView {
  const dom = document.createElement("div");
  dom.className = className;
  const root = createRoot(dom);
  // At once, so CodeMirror measures the tooltip with its content in it.
  flushSync(() => root.render(content));
  // Not at once: CodeMirror can drop a tooltip while React commits the page (an editor that unmounts),
  // and React refuses to unmount a root in the middle of that.
  return { dom, destroy: () => queueMicrotask(() => root.unmount()) };
}

/** IPython's docs for a name: signature, docstring, type. They scroll inside a capped box. */
export function docsTooltip(text: string): TooltipView {
  return reactTooltip(
    "kernel-doc",
    <pre className="kernel-doc-text">
      <Ansi text={text} />
    </pre>,
  );
}

/** The signature of the call being typed, coloured as code. */
export function signatureTooltip(signature: string): TooltipView {
  return reactTooltip("kernel-signature", <code>{highlightPython(signature)}</code>);
}
