/**
 * The Output widget (`interact`, `with out:`). Its package, `@jupyter-widgets/output`, is only a name:
 * every front end brings its own model and view. Quire's view draws the model's `outputs` with the
 * component that draws a cell's outputs, so they look and behave the same (sandboxed HTML included).
 *
 * The page never fills `outputs`: the server takes the captured messages (server: kernel/widgets.py).
 */

import { DOMWidgetModel, DOMWidgetView } from "@jupyter-widgets/base";
import { type Root, createRoot } from "react-dom/client";
import { Outputs } from "../outputs/Outputs";
import type { Output } from "../protocol/types";
import { WidgetLinkContext } from "./context";
import type { WidgetManager } from "./manager";

export const OUTPUT_MODULE = "@jupyter-widgets/output";
export const OUTPUT_VERSION = "1.0.0";

export class OutputModel extends DOMWidgetModel {
  override defaults(): Record<string, unknown> {
    return {
      ...super.defaults(),
      _model_name: "OutputModel",
      _view_name: "OutputView",
      _model_module: OUTPUT_MODULE,
      _view_module: OUTPUT_MODULE,
      _model_module_version: OUTPUT_VERSION,
      _view_module_version: OUTPUT_VERSION,
      msg_id: "",
      outputs: [],
    };
  }
}

export class OutputView extends DOMWidgetView {
  private root: Root | null = null;
  private removed = false;

  override render(): void {
    this.el.classList.add("jupyter-widgets", "widget-output");
    // The outputs are drawn once the view is on the page: a widget among them is attached to its place
    // there, and that place must be on the page too.
    void this.displayed.then(() => {
      if (this.removed) return;
      this.root = createRoot(this.el);
      this.update();
    });
  }

  override update(): void {
    const manager = this.model.widget_manager as WidgetManager;
    this.root?.render(
      <WidgetLinkContext value={manager.link}>
        <Outputs outputs={this.model.get("outputs") as Output[]} />
      </WidgetLinkContext>,
    );
  }

  override remove(): this {
    this.removed = true;
    const root = this.root;
    this.root = null;
    // Not at once: a view can be removed while React commits the page, and React refuses to unmount a
    // root in the middle of that.
    if (root !== null) queueMicrotask(() => root.unmount());
    return super.remove();
  }
}
