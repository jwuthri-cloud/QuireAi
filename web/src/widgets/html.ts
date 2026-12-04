/** The widgets that show HTML from the kernel. The library writes that HTML into the page as it is.
 * A notebook is untrusted, so these views sanitise it first, like an HTML output (outputs/HtmlOutput). */

import { HTMLMathView, HTMLView } from "@jupyter-widgets/controls";
import { sanitizeHtml } from "../outputs/HtmlOutput";

export class SafeHTMLView extends HTMLView {
  // Replaces the library's `update`, which is one line: the raw value into `content`.
  override update(): void {
    this.content.innerHTML = sanitizeHtml(String(this.model.get("value")));
  }
}

export class SafeHTMLMathView extends HTMLMathView {
  override update(): void {
    this.content.innerHTML = sanitizeHtml(String(this.model.get("value")));
    this.typeset(this.content);
  }
}
