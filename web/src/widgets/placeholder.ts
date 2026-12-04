/** Stands in for a widget that cannot be made: one quiet line says why, in the widget's place. It is a
 * widget itself, so a box that holds it still draws its other children. */

import { DOMWidgetModel, DOMWidgetView } from "@jupyter-widgets/base";

export class PlaceholderModel extends DOMWidgetModel {
  /** The line to show. */
  get problem(): string {
    return String(this.get("problem"));
  }
}

export class PlaceholderView extends DOMWidgetView {
  override render(): void {
    this.el.classList.add("out-stream", "out-note", "widget-placeholder");
    this.el.textContent = (this.model as PlaceholderModel).problem;
  }
}
